"""Records of scheduled runs: `job_runs` and `provider_runs` (migration 014).

Writers are fail-soft: a database that is down or has no monitor tables never makes a job
fail, it only means the run is not recorded (logged once per process). Every error text goes
through `core.redact.redact()` before it is stored.
"""

from __future__ import annotations

import logging
import os
import re
from collections import Counter
from datetime import date, datetime, timezone
from typing import Any, Callable, Iterable

from core.db import is_sqlite as _is_sqlite
from core.redact import redact

logger = logging.getLogger("core.jobs")

# A provider that exits 0 but skipped part of its work prints one line starting with this
# marker on stderr; the ingest records the run as `partial` with the (redacted) line as error.
PARTIAL_MARKER = "PROVIDER_PARTIAL"
_PARTIAL_RE = re.compile(rf"{PARTIAL_MARKER}\b.*")
_TRACEBACK = "Traceback (most recent call last)"

# Exit code of `run_ingestion.py --exit-partial` when no step failed but one was partial: the
# scheduler turns it into the status `partial` of a request. Without the flag it stays 0.
PARTIAL_EXIT = 3
# Exit code of `run_ingestion.py --only X` when X is switched off or skipped by INGESTION_SKIP:
# nothing was run, which is not a success. A request ends `refused` with a plain text.
REFUSED_EXIT = 6
# A file named by this variable receives the number of rows a statement import added: the
# scheduler sets it for a request of the settings page, and tells the user.
NEW_ROWS_VAR = "AERARIUM_NEW_ROWS_FILE"

_warned = False


def report_new_rows(count: int) -> None:
    """Tell who started this import how many rows are new. Nothing to do from a terminal."""
    path = os.environ.get(NEW_ROWS_VAR)
    if not path:
        return
    try:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(str(count))
    except OSError as exc:      # the import is done: only the number is missing from the page
        logger.warning("the number of new rows was not reported (%s)", type(exc).__name__)


def _ph(conn: Any) -> str:
    return "?" if _is_sqlite(conn) else "%s"


def _stamp(conn: Any, value: datetime) -> Any:
    return value.isoformat() if _is_sqlite(conn) else value


def _open_postgres() -> Any:
    import psycopg

    from core.db import pg_conninfo

    return psycopg.connect(**pg_conninfo())


def _warn_once(what: str, exc: Exception) -> None:
    global _warned
    if _warned:
        return
    _warned = True
    logger.warning("%s not recorded (%s: %s); further failures are not logged.",
                   what, type(exc).__name__, redact(str(exc), 200))


def _write(what: str, conn: Any, work: Callable[[Any], Any]) -> Any:
    """Runs `work(conn)` and commits; opens (and closes) a Postgres connection when `conn` is
    None. Returns the work's result, or None after logging once if anything failed."""
    own = conn is None
    try:
        if own:
            conn = _open_postgres()
        try:
            result = work(conn)
            conn.commit()
            return result
        except Exception:
            if not own:
                try:
                    conn.rollback()
                except Exception:  # noqa: BLE001 — the connection may be gone already
                    pass
            raise
        finally:
            if own:
                conn.close()
    except Exception as exc:  # noqa: BLE001 — recording must never break a job
        _warn_once(what, exc)
        return None


def record_job_run(job: str, started_at: datetime, status: str, error: str | None = None,
                   conn: Any = None, finished_at: datetime | None = None) -> int | None:
    """Writes one `job_runs` row and returns its id (None if it could not be written)."""
    finished_at = finished_at or datetime.now(timezone.utc)
    error = redact(error)

    def work(c: Any) -> int:
        ph = _ph(c)
        row = c.execute(
            "INSERT INTO job_runs (job, started_at, finished_at, status, error) "
            f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph}) RETURNING id",
            (job, _stamp(c, started_at), _stamp(c, finished_at), status, error)).fetchone()
        return row[0]

    return _write("job run", conn, work)


def record_provider_runs(job_run_id: int,
                         runs: list[tuple[str, str, int | None, str | None]],
                         conn: Any = None) -> None:
    """Writes one `provider_runs` row per `(provider_id, status, exit_code, error)`."""
    rows = [(job_run_id, provider_id, status, exit_code, redact(error))
            for provider_id, status, exit_code, error in runs]

    def work(c: Any) -> None:
        ph = _ph(c)
        # on a cursor: a psycopg 3 connection has no executemany (sqlite3 has both)
        c.cursor().executemany(
            "INSERT INTO provider_runs (job_run_id, provider_id, status, exit_code, error) "
            f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph})", rows)

    _write("provider runs", conn, work)


def record_manual_upload(conn: Any, dialect: str, *, provider_id: str, origin: str, status: str,
                         http_status: int | None, message: str,
                         rows: int | None = None, new_rows: int | None = None,
                         last_movement: date | None = None) -> None:
    """Writes one `manual_uploads` row (an upload of a manual source, accepted or rejected) and
    commits. `dialect` is `"sqlite"` or `"postgres"`. Fail-soft like the other writers: it never
    raises, so a broken registry can't change what the uploader is told. `message` is redacted."""
    sqlite = dialect == "sqlite"
    ph = "?" if sqlite else "%s"
    received_at = datetime.now(timezone.utc)
    params = (provider_id, received_at.isoformat() if sqlite else received_at, origin, status,
              http_status, redact(message), rows, new_rows,
              last_movement.isoformat() if sqlite and last_movement else last_movement)

    def work(c: Any) -> None:
        c.execute("INSERT INTO manual_uploads (provider_id, received_at, origin, status, "
                  "http_status, message, rows, new_rows, last_movement) "
                  f"VALUES ({', '.join([ph] * 9)})", params)

    _write("manual upload", conn, work)


def recorded(job: str, func: Callable[[], int], *, conn: Any = None, enabled: bool = True) -> int:
    """Runs `func()` (a `main` returning an exit code) and records it as a `job_runs` row:
    `ok` for 0, `failed` otherwise or when it raises (the exception propagates)."""
    if not enabled:
        return func()
    started = datetime.now(timezone.utc)
    try:
        code = func()
    except Exception as exc:
        record_job_run(job, started, "failed", f"{type(exc).__name__}: {exc}", conn=conn)
        raise
    record_job_run(job, started, "ok" if code == 0 else "failed",
                   None if code == 0 else f"exit code {code}", conn=conn)
    return code


def extract_error(lines: Iterable[str]) -> str | None:
    """Why a process failed, from the tail of its stderr: the first line containing the word
    `ERROR` (not `ASPSP_ERROR`, a code quoted in warnings) plus the exception line of the last
    `Traceback`, redacted. None if neither is there."""
    lines = list(lines)
    first_error = next((line.strip() for line in lines if re.search(r"\bERROR\b", line)), None)
    exception_line = None
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].startswith(_TRACEBACK):
            exception_line = next((line.strip() for line in lines[index + 1:]
                                   if line.strip() and not line[0].isspace()), None)
            break
    parts = [part for part in (first_error, exception_line) if part]
    if len(parts) == 2 and parts[1] in parts[0]:
        parts = parts[:1]
    return redact(" | ".join(parts)) if parts else None


def format_partial(skipped: int, total: int, reasons: Iterable[str]) -> str:
    """The one line a provider prints when it skipped part of its work, e.g.
    `PROVIDER_PARTIAL skipped=2 total=5 reasons=HTTP 400 x1, HTTP 429 x1`.
    `reasons` are short labels (never account ids, IBANs or names)."""
    return f"{PARTIAL_MARKER} skipped={skipped} total={total} {format_reasons(reasons)}"


def format_reasons(reasons: Iterable[str]) -> str:
    """`reasons=HTTP 400 x2, HTTP 429 x1`, the most frequent first."""
    counts = sorted(Counter(reasons).items(), key=lambda item: (-item[1], item[0]))
    return "reasons=" + ", ".join(f"{reason} x{count}" for reason, count in counts)


def parse_reasons(error: str | None) -> dict[str, int]:
    """What `format_reasons` wrote in a stored error, as `{reason: count}`; `{}` if nothing."""
    match = re.search(r"\breasons=([^|]*)", error or "")
    items = re.findall(r"\s*([^,]+?) x(\d+)(?:,|\s*$)", match[1]) if match else []
    return {reason: int(count) for reason, count in items}


def extract_partial(lines: Iterable[str]) -> str | None:
    """The last partial-result line in `lines` (from its marker on), redacted; None if absent."""
    found = None
    for line in lines:
        match = _PARTIAL_RE.search(line)
        if match:
            found = match.group(0).strip()
    return redact(found) if found else None
