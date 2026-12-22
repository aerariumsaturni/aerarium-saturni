"""Runs asked from outside the schedule: rows of `job_requests` (migration 016).

The control service (settings page) inserts a `queued` row with `enqueue`; the scheduler loop
polls for them and runs one at a time, under the same guard as the scheduled jobs, with
`run_next`. The list of requests is fixed here: each has a validator for its parameters and
builds its own command. A row can name nothing else, and a parameter is never passed through a
shell or taken as a command (`{"bank": "x; rm -rf /"}` is refused).

Status of a row: `queued` -> `running` -> `ok` | `partial` | `failed`; or `refused` when it
cannot or must not run (unknown job, bad parameters, a request type's `precheck` said no). A
`running` row left by a crash is closed as `failed` by the scheduler's `recover()`, never rerun.

A request never touches `scheduler_state`: it neither counts as nor cancels a scheduled run.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

from core import overrides, settings
from core.i18n import t
from core.joblock import REQUESTED_VAR
from core.notify.selftest import send_test
from core.jobs import NEW_ROWS_VAR, PARTIAL_EXIT, REFUSED_EXIT, _ph, _stamp
from core.redact import redact
from core.state import _aware
from scheduler import bank_quota

log = logging.getLogger("scheduler.requests")

OPEN = ("queued", "running")
_ENQUEUE_TRIES = 3
TIMEOUT_EXIT = 124   # as `scheduler.loop.TIMEOUT_EXIT` (not imported: loop imports this module)

# Parameters are matched against these whole: no space, quote, `;`, `/` or `$` gets through.
_BANK = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
_PROVIDER = re.compile(r"[a-z][a-z0-9_]{0,39}")
_CHANNEL = re.compile(r"[a-z][a-z0-9_]{0,29}")
# A statement is stored by `control` under a name it chooses: 32 hex digits and the type.
_STATEMENT = re.compile(r"[0-9a-f]{32}\.(csv|pdf)")
# What each statement importer reads: the provider's module and the type of file.
STATEMENTS = {"revolutcsv": "csv", "buddybankpdf": "pdf"}

Precheck = Callable[[Any, dict, datetime], "str | None"]


@dataclass(frozen=True)
class RequestType:
    validate: Callable[[Any], dict]                         # clean params, or ValueError
    build: Callable[[dict], tuple[list[str], dict[str, str]]]   # argv and extra environment
    # Run-time refusal: a returned text ends the request as `refused` with that detail, and
    # nothing is spawned.
    precheck: Precheck | None = None
    # Done in the scheduler's own process instead of a command: `(status, detail)`. For what has
    # to say what happened in words (the test notification), which an exit code cannot.
    inline: Callable[[dict], tuple[str, str | None]] | None = None
    # How the exit code of the command reads: `(status, detail)`. Default: `_outcome`.
    outcome: Callable[[int], tuple[str, str | None]] | None = None
    # The command reports how many rows it added (`core.jobs.report_new_rows`): the words for a
    # success, given that number.
    counted: Callable[[int], str] | None = None


def _exact(params: Any, keys: tuple[str, ...]) -> dict:
    if not isinstance(params, dict) or set(params) != set(keys):
        raise ValueError(f"parameters must be exactly {list(keys)}")
    return params


def _text(value: Any, pattern: re.Pattern, what: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"invalid {what}")
    return value


def _provider(params: Any) -> dict:
    provider = _text(_exact(params, ("provider",))["provider"], _PROVIDER, "provider")
    from core import providers
    known = providers.registry().get(provider)
    if known is None or not known.ingest_module:
        raise ValueError(f"unknown provider {provider!r}")
    return {"provider": provider}


def _bank(params: Any) -> dict:
    return {"bank": _text(_exact(params, ("bank",))["bank"], _BANK, "bank")}


def _nothing(params: Any) -> dict:
    if params not in ({}, None):
        raise ValueError("this request takes no parameters")
    return {}


def _channel(params: Any) -> dict:
    return {"channel": _text(_exact(params, ("channel",))["channel"], _CHANNEL, "channel")}


def _statement(params: Any) -> dict:
    given = _exact(params, ("provider", "file"))
    provider = given["provider"]
    if provider not in STATEMENTS:
        raise ValueError("unknown statement provider")
    name = _text(given["file"], _STATEMENT, "file")
    if not name.endswith("." + STATEMENTS[provider]):
        raise ValueError("this provider does not read this type of file")
    return {"provider": provider, "file": name}


def import_dir() -> Path:
    """Where `control` puts uploaded statements; the scheduler mounts it read-only."""
    return Path(os.environ.get("IMPORT_DIR") or "data/import")


def _statement_path(params: dict) -> Path:
    return import_dir() / params["file"]


def _statement_check(conn: Any, params: dict, now: datetime) -> str | None:
    path = _statement_path(params)
    # The name is checked whole above, so it cannot leave the folder; a link placed in it still
    # could, and a file that is not a plain file is not a statement `control` stored.
    if path.is_symlink() or not path.is_file():
        return t("scheduler.request.no_file")
    return None


def _channel_check(conn: Any, params: dict, now: datetime) -> str | None:
    from core.notify import available_channels

    if params["channel"] not in available_channels():
        return t("scheduler.request.no_channel")
    return None


def _notify_inline(params: dict) -> tuple[str, str | None]:
    status, text, technical = send_test(params["channel"])
    return status, text + (f"\n{technical}" if technical else "")


def _command_outcome(failure_key: str) -> Callable[[int], tuple[str, str | None]]:
    def outcome(code: int) -> tuple[str, str | None]:
        return ("ok", None) if code == 0 else ("failed", t(failure_key, code=code))
    return outcome


def _import_outcome(code: int) -> tuple[str, str | None]:
    if code == REFUSED_EXIT:
        return "refused", t("scheduler.request.import_no_bank")
    return _command_outcome("scheduler.request.import_failed")(code)


def _imported(count: int) -> str:
    if count == 0:
        return t("scheduler.request.import_nothing_new")
    return t("scheduler.request.import_done" + ("_one" if count == 1 else ""), count=count)


def _read_count(path: str) -> int | None:
    try:
        return int(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):       # it reported nothing: the run itself still counts
        return None


@contextlib.contextmanager
def _rows_file(wanted: bool) -> Iterator[str | None]:
    if not wanted:
        yield None
        return
    with tempfile.TemporaryDirectory(prefix="aerarium-") as folder:
        yield str(Path(folder) / "new_rows")


def _bank_check(job: str) -> Precheck:
    """The bank access quota, asked again just before the run: the page checked when the button
    was pressed, and anything may have run since."""
    return lambda conn, params, now: bank_quota.refusal(conn, job, params, now)


_RUN = ["python", "-u", "run_ingestion.py", "--exit-partial"]
_ENV = {REQUESTED_VAR: "1"}

REQUESTS: dict[str, RequestType] = {
    # One provider, then the pipeline steps (paypal, categorie). Recorded as `ingest-partial`.
    "ingest-provider": RequestType(
        _provider, lambda p: (_RUN + ["--only", p["provider"]], _ENV), _bank_check("ingest-provider")),
    # One bank of Enable Banking, then the pipeline steps. Recorded as `ingest-partial`.
    "ingest-bank": RequestType(
        _bank, lambda p: (_RUN + ["--only", "enablebanking", "--bank", p["bank"]], _ENV),
        _bank_check("ingest-bank")),
    # The complete ingest, as the daily one. Recorded as `ingest`, but it leaves the schedule's
    # own state alone: the daily run stays owed.
    "ingest-all": RequestType(_nothing, lambda p: (list(_RUN), _ENV), _bank_check("ingest-all")),
    # None of these calls a bank, so none asks the quota. All wait for the job lock like the rest.
    "backup": RequestType(_nothing, lambda p: (["python", "-m", "jobs.run_backup"], _ENV),
                          outcome=_command_outcome("scheduler.request.backup_failed")),
    "doctor": RequestType(_nothing, lambda p: (["python", "-m", "core.doctor"], _ENV),
                          outcome=_command_outcome("scheduler.request.doctor_failed")),
    "notify-test": RequestType(_channel, lambda p: ([], {}), _channel_check, inline=_notify_inline),
    "import-statement": RequestType(
        _statement,
        lambda p: (["python", "-m", f"connectors.{p['provider']}.run", str(_statement_path(p))], _ENV),
        _statement_check, outcome=_import_outcome, counted=_imported),
}


def validate(job: str, params: Any) -> dict:
    """The clean parameters of a request, or `ValueError` (unknown job, unexpected or invalid
    parameter)."""
    spec = REQUESTS.get(job)
    if spec is None:
        raise ValueError(f"unknown job {job!r}")
    return spec.validate(params)


def _canonical(params: dict) -> str:
    return json.dumps(params, sort_keys=True, separators=(",", ":"))


def _params_sql(conn: Any) -> str:
    return f"{_ph(conn)}::jsonb" if _ph(conn) == "%s" else "?"


def _decode(raw: Any) -> Any:
    return json.loads(raw) if isinstance(raw, (str, bytes)) else raw


# -------------------------------------------------------------------------------- queue side

def enqueue(conn: Any, job: str, params: dict, *, now: datetime | None = None) -> int:
    """Queue a request and return its id. `ValueError` for an unknown job or parameters.
    An identical request already queued or running is returned instead of a second one: the
    partial unique index decides, so two callers at once (two tabs, two processes) get the same
    id."""
    text = _canonical(validate(job, params))
    ph = _ph(conn)
    when = now or datetime.now().astimezone()
    for _ in range(_ENQUEUE_TRIES):
        row = conn.execute(
            f"INSERT INTO job_requests (job, params, requested_at) VALUES ({ph}, {_params_sql(conn)}, "
            f"{ph}) ON CONFLICT DO NOTHING RETURNING id", (job, text, _stamp(conn, when))).fetchone()
        if row:
            conn.commit()
            return row[0]
        found = find_open(conn, job, params)
        if found is not None:
            return found
        # the identical request finished between the insert and the select: insert again
    raise RuntimeError("could not queue the request")


def get(conn: Any, request_id: int) -> dict | None:
    row = conn.execute(
        "SELECT id, job, params, requested_at, started_at, finished_at, status, detail "
        f"FROM job_requests WHERE id = {_ph(conn)}", (request_id,)).fetchone()
    if row is None:
        return None
    return {"id": row[0], "job": row[1], "params": _decode(row[2]),
            "requested_at": _aware(row[3]), "started_at": _aware(row[4]),
            "finished_at": _aware(row[5]), "status": row[6], "detail": row[7]}


def find_open(conn: Any, job: str, params: dict) -> int | None:
    """The identical request that is queued or running, if any."""
    row = conn.execute(
        f"SELECT id FROM job_requests WHERE job = {_ph(conn)} AND params = {_params_sql(conn)} "
        "AND status IN ('queued', 'running') ORDER BY id LIMIT 1",
        (job, _canonical(validate(job, params)))).fetchone()
    conn.commit()
    return row[0] if row else None


def has_open(conn: Any) -> bool:
    """A request is waiting or marked running: the poll has something to look at. (Whoever
    holds the guard knows a `running` row is dead: nothing is running.)"""
    row = conn.execute("SELECT 1 FROM job_requests WHERE status IN ('queued', 'running') "
                       "LIMIT 1").fetchone()
    conn.commit()   # a poll must not leave a transaction open
    return row is not None


# -------------------------------------------------------------------------------- run side

def _finish(conn: Any, request_id: int, status: str, now: datetime, detail: str | None) -> None:
    ph = _ph(conn)
    conn.execute(f"UPDATE job_requests SET status = {ph}, finished_at = {ph}, detail = {ph} "
                 f"WHERE id = {ph}", (status, _stamp(conn, now), redact(detail), request_id))
    conn.commit()


def close_stale(conn: Any, now: datetime) -> int:
    """`running` rows left by a crash or restart become `failed` (never rerun). Returns how many."""
    ph = _ph(conn)
    cursor = conn.execute(
        f"UPDATE job_requests SET status = 'failed', finished_at = {ph}, detail = {ph} "
        "WHERE status = 'running'", (_stamp(conn, now), t("scheduler.request.stale")))
    conn.commit()
    return max(cursor.rowcount, 0)


def _outcome(code: int, timeout: float) -> tuple[str, str | None]:
    if code == 0:
        return "ok", None
    if code == REFUSED_EXIT:
        return "refused", t("scheduler.request.source_off")
    if code == PARTIAL_EXIT:
        return "partial", t("scheduler.request.partial")
    if code == TIMEOUT_EXIT:
        return "failed", t("scheduler.request.timeout", minutes=int(timeout // 60))
    return "failed", t("scheduler.request.exit", code=code)


def run_next(conn: Any, spawn: Callable[..., int], clock: Callable[[], datetime], *,
             fresh: Callable[[], Any] | None = None) -> bool:
    """Run the oldest queued request. The caller holds the job guard. Returns False when nothing
    was queued, True when a request was taken (run, or refused).

    `fresh()`, when given, returns a context manager yielding a new connection (or None) for the
    outcome: a run can last long enough for Postgres to restart. The state `running` is committed
    before anything is spawned. Raises only for a database failure before the spawn (nothing is
    spawned then) or for Ctrl-C / SIGTERM, after the outcome is written."""
    row = conn.execute("SELECT id, job, params FROM job_requests WHERE status = 'queued' "
                       "ORDER BY id LIMIT 1").fetchone()
    if row is None:
        conn.commit()
        return False
    request_id, job, raw = row
    now = clock()
    spec = REQUESTS.get(job)
    try:
        if spec is None:
            raise ValueError("unknown job")
        params = spec.validate(_decode(raw))
    except (ValueError, TypeError, json.JSONDecodeError):
        log.warning("request %s (%s) refused: unknown job or invalid parameters", request_id, job)
        _finish(conn, request_id, "refused", now, t("scheduler.request.invalid"))
        return True
    if spec.precheck is not None:
        try:
            refusal = spec.precheck(conn, params, now)
        except Exception as exc:  # noqa: BLE001 — a failing check must never let the run through
            conn.rollback()
            log.error("precheck of request %s failed: %s", request_id,
                      redact(f"{type(exc).__name__}: {exc}"))
            _finish(conn, request_id, "failed", now, t("scheduler.request.check_failed"))
            return True
        if refusal:
            _finish(conn, request_id, "refused", now, refusal)
            return True
    ph = _ph(conn)
    claimed = conn.execute(
        f"UPDATE job_requests SET status = 'running', started_at = {ph} WHERE id = {ph} "
        "AND status = 'queued'", (_stamp(conn, now), request_id))
    conn.commit()
    if claimed.rowcount == 0:   # another scheduler took it
        return True

    timeout = settings.get("SCHEDULER_JOB_TIMEOUT_MINUTES") * 60
    interrupted: BaseException | None = None
    try:
        overrides.apply()
        if spec.inline is not None:
            log.info("running request %s (%s)", request_id, job)
            status, detail = spec.inline(params)
        else:
            argv, env = spec.build(params)
            log.info("starting request %s (%s): %s", request_id, job, " ".join(argv))
            with _rows_file(spec.counted is not None) as rows:
                if rows:
                    env = {**env, NEW_ROWS_VAR: rows}
                code = spawn(job, argv, timeout, **({"env": env} if env else {}))
                count = _read_count(rows) if rows else None
            # A timeout reads the same everywhere; otherwise the request's own words, if it has.
            own = spec.outcome is not None and code != TIMEOUT_EXIT
            status, detail = spec.outcome(code) if own else _outcome(code, timeout)
            if status == "ok" and count is not None:
                detail = spec.counted(count)
    except Exception as exc:  # noqa: BLE001 — not a database problem: the run failed
        error = redact(f"{type(exc).__name__}: {exc}")
        log.error("request %s could not be run: %s", request_id, error, exc_info=True)
        status, detail = "failed", t("scheduler.request.not_started", error=type(exc).__name__)
    except BaseException as exc:  # noqa: BLE001 — Ctrl-C / SIGTERM: record, then re-raise
        interrupted = exc
        status, detail = "failed", t("scheduler.request.interrupted")
    log.log(logging.INFO if status in ("ok", "partial") else logging.ERROR,
            "request %s (%s) finished: %s", request_id, job, status)
    end = clock()
    with (fresh() if fresh else contextlib.nullcontext(None)) as other:
        out = other if other is not None else conn
        try:
            _finish(out, request_id, status, end, detail)
        except Exception as exc:  # noqa: BLE001 — the row stays `running`: recover() closes it
            log.error("outcome of request %s not stored: %s", request_id,
                      redact(f"{type(exc).__name__}: {exc}"))
            try:
                out.rollback()
            except Exception:  # noqa: BLE001
                pass
    if interrupted is not None:
        raise interrupted
    return True
