"""The scheduler loop: which jobs are due, state kept before each spawn, one job at a time.

Safety (bank-access quota):
- `scheduler_state.last_started_at` is committed *before* the job is spawned, so a job whose own
  `job_runs` write is lost is still never run twice for one occurrence;
- a job is due when its latest scheduled time is after its last start, so any number of missed
  occurrences gives one catch-up run, never several;
- a job with no state row is not due (a fresh install does not fire everything at once): its row
  is created, and it waits for its next occurrence;
- a database error means nothing is spawned.

Requests (rows of `job_requests`, asked from the settings page) are polled every
`REQUEST_POLL_SECONDS` between ticks and run one at a time under the same guard. The schedule
(heartbeat, due jobs) still runs once a minute and does not depend on the requests: a missing
table or any error in that path is logged once and retried on the next tick.

Limit of the guard on the scheduler side: the lock lives on the scheduler's own database
connection. If that connection dies while a job runs (Postgres restarted), the lock is gone and
the scheduler cannot know until its next query; a child it spawned cannot see this either, since
it runs under `AERARIUM_JOB_LOCK_HELD` and does not hold a lock of its own. A job started by hand
meanwhile may overlap it. A run started by hand (`run_ingestion.py`) does not have this gap: it
holds its own connection, checks it before each step and takes the lock again.
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from core import joblock, overrides, settings
from core.jobs import _is_sqlite, _ph, _stamp, record_job_run
from core.joblock import HELD_VAR, LOCK_KEY  # noqa: F401 — LOCK_KEY: where it used to live
from core.redact import redact
from core.state import _aware, table_exists
from scheduler import requests
from scheduler.cron import Cron, CronError, parse
from scheduler.jobs import JOBS, Job, schedule_of

log = logging.getLogger("scheduler")

HEARTBEAT = "__scheduler__"
TICK_SECONDS = 60
REQUEST_POLL_SECONDS = 5
TIMEOUT_EXIT = 124   # as `timeout(1)`
NOT_FOUND_EXIT = 127

Spawn = Callable[[str, list[str], float], int]


class Busy(Exception):
    """Another scheduler process is running a job."""


def due(now: datetime, last_started: datetime | None, cron: Cron,
        not_before: datetime | None = None) -> bool:
    """True when the latest scheduled time at or before `now` is after `last_started`.
    Without a last start (no state row) nothing is due. An occurrence before `not_before` (when
    the page last changed this schedule) does not count: moving 07:00 to 12:00 at 13:00 must not
    start the job within the minute."""
    if last_started is None:
        return False
    latest = cron.previous(now)
    if latest is not None and not_before is not None and latest < not_before:
        return False
    return latest is not None and latest > last_started


def _kill(proc: subprocess.Popen) -> None:
    """Kill the process and, where there are process groups, everything it started."""
    if os.name == "posix" and hasattr(os, "killpg"):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except OSError:
            pass
    proc.kill()


def spawn_subprocess(name: str, argv: list[str], timeout: float,
                     env: dict[str, str] | None = None) -> int:
    """Run `argv` with this process's environment (the page's values included, with what each
    key had before so the child can restore it) plus `env`, and `AERARIUM_JOB_LOCK_HELD=1`: the
    child runs under the scheduler's lock and must not take it again. That variable goes into the
    child's environment only, never into this process's. Streaming stdout and stderr line by line with
    a `[name] ` prefix. Returns the exit code; `TIMEOUT_EXIT` when it overran `timeout` seconds
    (the process is killed), `NOT_FOUND_EXIT` when the program could not be started."""
    child_env = overrides.child_environment()
    child_env.update(env or {})
    child_env[HELD_VAR] = "1"
    try:
        # Own session on POSIX: on a timeout the whole process group dies, so the children of a
        # shell script (pg_dump, gpg, ...) do not outlive it.
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", bufsize=1,
                                env=child_env,
                                start_new_session=(os.name == "posix"))
    except OSError as exc:
        log.error("%s could not be started: %s", name, redact(str(exc)))
        return NOT_FOUND_EXIT

    def pump() -> None:
        for line in proc.stdout:
            print(f"[{name}] {line.rstrip()}", flush=True)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill(proc)
        proc.wait()
        code = TIMEOUT_EXIT
    except BaseException:  # Ctrl-C, SIGTERM: the job is in its own session and would outlive us
        _kill(proc)
        proc.wait()
        reader.join(timeout=5)
        raise
    reader.join(timeout=5)
    return code


# ---------------------------------------------------------------------------- state table

def read_state(conn: Any) -> dict[str, dict]:
    rows = conn.execute("SELECT job, last_started_at, last_finished_at, last_status "
                        "FROM scheduler_state").fetchall()
    return {job: {"started": _aware(started), "finished": _aware(finished), "status": status}
            for job, started, finished, status in rows}


def _seed(conn: Any, job: str, now: datetime) -> None:
    """First sight of a job: remember when, so only occurrences after now are due."""
    ph = _ph(conn)
    conn.execute(
        f"INSERT INTO scheduler_state (job, last_started_at) VALUES ({ph}, {ph}) "
        "ON CONFLICT (job) DO UPDATE SET last_started_at = "
        "COALESCE(scheduler_state.last_started_at, EXCLUDED.last_started_at)",
        (job, _stamp(conn, now)))
    conn.commit()


def _mark_running(conn: Any, job: str, now: datetime) -> None:
    ph = _ph(conn)
    conn.execute(
        f"INSERT INTO scheduler_state (job, last_started_at, last_finished_at, last_status) "
        f"VALUES ({ph}, {ph}, NULL, 'running') "
        "ON CONFLICT (job) DO UPDATE SET last_started_at = EXCLUDED.last_started_at, "
        "last_finished_at = NULL, last_status = 'running'", (job, _stamp(conn, now)))
    conn.commit()


def _mark_finished(conn: Any, job: str, now: datetime, ok: bool) -> None:
    ph = _ph(conn)
    conn.execute(f"UPDATE scheduler_state SET last_finished_at = {ph}, last_status = {ph} "
                 f"WHERE job = {ph}", (_stamp(conn, now), "ok" if ok else "failed", job))
    conn.commit()


def _heartbeat(conn: Any, now: datetime) -> None:
    ph = _ph(conn)
    stamp = _stamp(conn, now)
    conn.execute(
        f"INSERT INTO scheduler_state (job, last_started_at, last_finished_at, last_status) "
        f"VALUES ({ph}, {ph}, {ph}, 'ok') "
        "ON CONFLICT (job) DO UPDATE SET last_started_at = EXCLUDED.last_started_at, "
        "last_finished_at = EXCLUDED.last_finished_at, last_status = 'ok'",
        (HEARTBEAT, stamp, stamp))
    conn.commit()


def _timeout_seconds() -> float:
    return settings.get("SCHEDULER_JOB_TIMEOUT_MINUTES") * 60


def _timezone() -> ZoneInfo:
    return ZoneInfo(settings.get("APP_TIMEZONE"))


# ------------------------------------------------------------------- one job at a time, anywhere

def _acquire(conn: Any, now: datetime, *, ignore_young: bool = False) -> bool:
    """Take the "a job is running" guard. Postgres: a session advisory lock, held until
    `_release` or until the connection closes. SQLite (tests): refused while a `running` row is
    younger than the job timeout."""
    if _is_sqlite(conn):
        if ignore_young:  # recover(): the rows it closes are the ones the guard looks at
            return True
        rows = conn.execute("SELECT last_started_at FROM scheduler_state "
                            "WHERE last_status = 'running'").fetchall()
        limit = timedelta(seconds=_timeout_seconds())
        return not any(now - _aware(started) < limit for (started,) in rows if started)
    return joblock.try_lock(conn)


def _release(conn: Any) -> None:
    joblock.unlock(conn)


def _has_run_since(conn: Any, job: str, since: datetime) -> bool:
    row = conn.execute(f"SELECT MAX(started_at) FROM job_runs WHERE job = {_ph(conn)}",
                       (job,)).fetchone()
    latest = _aware(row[0]) if row and row[0] else None
    # Jobs that record themselves from a shell (backup.sh) write whole seconds, truncated down;
    # `since` has microseconds. Compare in whole seconds or the job's own row would not count.
    return latest is not None and latest >= since.replace(microsecond=0)


def _ensure_job_run(conn: Any, job: str, since: datetime, finished: datetime, error: str) -> None:
    """A job that failed before it could record itself (import error, bad arguments, killed)
    would be invisible to the monitor: write its `failed` row here."""
    if not _has_run_since(conn, job, since):
        record_job_run(job, since, "failed", error, conn=conn, finished_at=finished)


# ------------------------------------------------------------------------------ Scheduler

class Scheduler:
    """`connect`, `clock`, `spawn` and `sleep` are injected so the loop is testable."""

    def __init__(self, connect: Callable[[], Any], clock: Callable[[], datetime] | None = None,
                 spawn: Spawn = spawn_subprocess, sleep: Callable[[float], None] = time.sleep,
                 jobs: dict[str, Job] | None = None, close_connection: bool = True,
                 monotonic: Callable[[], float] | None = None):
        self.connect = connect
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.spawn = spawn
        self.sleep = sleep
        self.jobs = JOBS if jobs is None else jobs
        self.close_connection = close_connection
        self._reported: set[tuple[str, str]] = set()
        # The requests path: ready once the table was seen; after a failure it waits for the
        # next tick, and logs each kind of failure once until it works again.
        self._requests_ready = False
        self._requests_retry_at: float | None = None
        self._requests_logged: set[str] = set()
        # Without an injected wall clock the minute is measured on the monotonic clock; with
        # one (tests) it follows that clock, so a test controls time with one object.
        self.monotonic = monotonic or (time.monotonic if clock is None
                                       else (lambda: self.clock().timestamp()))
        # When a `changed_at` stamp ahead of the clock was first seen (see `_not_before`).
        self._future_seen: dict[tuple[str, str], datetime] = {}

    # -- schedules
    def schedules(self) -> dict[str, Cron]:
        """Cron of every enabled job. An invalid expression is logged once and skipped."""
        result: dict[str, Cron] = {}
        for name, job in self.jobs.items():
            expr = schedule_of(job)
            if expr is None:
                continue
            try:
                result[name] = parse(expr)
            except CronError as exc:
                if (job.setting, expr) not in self._reported:
                    self._reported.add((job.setting, expr))
                    log.error("%s is ignored, the job will not run: %s", job.setting, exc)
        return result

    # -- connection
    def _open(self) -> Any | None:
        try:
            return self.connect()
        except Exception as exc:  # noqa: BLE001
            log.error("database unreachable, nothing is run: %s",
                      redact(f"{type(exc).__name__}: {exc}"))
            return None

    def _close(self, conn: Any) -> None:
        if not self.close_connection:
            return
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _rollback(conn: Any) -> None:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001 — the connection may be gone
            pass

    # -- operations
    def recover(self) -> bool:
        """A job still `running` was cut short by a crash or restart of this container. It is
        closed as `failed` (with a `job_runs` row if it left none, so the monitor sees it); it
        is not rerun, its occurrence was started. Returns True when the database was read and
        nothing is left to close, False when it could not be done (database down, another
        scheduler holds the guard): the caller tries again before starting any job."""
        conn = self._open()
        if conn is None:
            return False
        try:
            now = self.clock()
            if not _acquire(conn, now, ignore_young=True):
                log.warning("another scheduler is running a job, stale runs are left alone")
                return False
            try:
                ph = _ph(conn)
                rows = conn.execute("SELECT job, last_started_at FROM scheduler_state "
                                    "WHERE last_status = 'running'").fetchall()
                for job, started in rows:
                    log.warning("%s was running when the scheduler stopped; marked failed, "
                                "not rerun", job)
                    if job != HEARTBEAT and started is not None:
                        _ensure_job_run(conn, job, _aware(started), now,
                                        "scheduler stopped while the job was running")
                conn.execute(f"UPDATE scheduler_state SET last_status = 'failed', "
                             f"last_finished_at = {ph} WHERE last_status = 'running'",
                             (_stamp(conn, now),))
                conn.commit()
                self._close_stale_requests(conn, now)
                return True
            finally:
                _release(conn)
        except Exception as exc:  # noqa: BLE001
            log.error("database error while closing stale runs: %s",
                      redact(f"{type(exc).__name__}: {exc}"))
            self._rollback(conn)
            return False
        finally:
            self._close(conn)

    def _close_stale_requests(self, conn: Any, now: datetime) -> None:
        """A request left `running` by a crash is `failed`, never rerun. A missing table (016
        not applied) is not an error here."""
        try:
            if not table_exists(conn, "job_requests"):
                return
            closed = requests.close_stale(conn, now)
            if closed:
                log.warning("%s request(s) were running when the scheduler stopped; marked "
                            "failed, not rerun", closed)
        except Exception as exc:  # noqa: BLE001 — the schedule's recovery stands either way
            self._rollback(conn)
            self._log_requests_once("recover", f"{type(exc).__name__}: {exc}")

    def _execute(self, conn: Any, job: Job) -> int:
        """State first, then the job, then the outcome. Raises if the state cannot be written
        (nothing is spawned in that case). The caller holds the guard."""
        timeout = _timeout_seconds()
        started = self.clock()
        _mark_running(conn, job.name, started)
        error = None
        interrupted: BaseException | None = None
        try:
            # One tick can run several long jobs: read the file again just before each spawn, so
            # a value saved or reset during the previous job counts for this one.
            overrides.apply()
            argv = job.argv(started)
            log.info("starting %s: %s", job.name, " ".join(argv))
            code = self.spawn(job.name, argv, timeout)
        except Exception as exc:  # noqa: BLE001 — not a database problem: the job failed
            code = 1
            error = redact(f"{type(exc).__name__}: {exc}")
            log.error("%s could not be run: %s", job.name, error, exc_info=True)
        except BaseException as exc:  # noqa: BLE001 — Ctrl-C / SIGTERM: record, then re-raise
            interrupted, code = exc, 130
            error = "interrupted: the scheduler was stopped while the job was running"
            log.error("%s %s", job.name, error)
        finished = self.clock()
        if error is None:
            if code == TIMEOUT_EXIT:
                error = f"timed out after {int(timeout // 60)} minutes"
                log.error("%s %s and was stopped", job.name, error)
            elif code != 0:
                error = f"exit code {code}"
            log.log(logging.INFO if code == 0 else logging.ERROR,
                    "%s finished with exit code %s", job.name, code)
        # The job may have lasted hours: Postgres may have restarted meanwhile, so the outcome
        # goes through a fresh connection (the old one is the fallback).
        fresh = self._open()
        out = fresh if fresh is not None else conn
        try:
            if code != 0:
                try:
                    _ensure_job_run(out, job.name, started, finished, error or f"exit code {code}")
                except Exception as exc:  # noqa: BLE001
                    log.error("run of %s not recorded in job_runs: %s", job.name,
                              redact(f"{type(exc).__name__}: {exc}"))
                    self._rollback(out)
            _mark_finished(out, job.name, finished, code == 0)
        except Exception as exc:  # noqa: BLE001 — the row stays `running`: still never rerun
            log.error("database error, outcome of %s not stored: %s", job.name,
                      redact(f"{type(exc).__name__}: {exc}"))
            self._rollback(out)
        finally:
            if fresh is not None:
                self._close(fresh)
        if interrupted is not None:
            raise interrupted
        return code

    def due_jobs(self, conn: Any, now: datetime, *, seed: bool = True) -> list[Job]:
        """Jobs due now, in order of the occurrence they owe. With `seed`, jobs seen for the first
        time get their state row (and are not due); without it nothing is written."""
        local = now.astimezone(_timezone())
        states = read_state(conn)
        owed: list[tuple[datetime, str]] = []
        for name, cron in self.schedules().items():
            last = (states.get(name) or {}).get("started")
            if last is None:
                if seed:
                    _seed(conn, name, now)
                continue
            if last > now:
                if ("future", name) not in self._reported:
                    self._reported.add(("future", name))
                    log.warning("%s: last start %s is in the future (clock skew?); it will not "
                                "be due until the clock passes it", name, last.isoformat())
                continue
            if due(local, last, cron, self._not_before(conn, self.jobs[name].setting, now,
                                                       store=seed)):
                owed.append((cron.previous(local), name))
        return [self.jobs[name] for _, name in sorted(owed)]

    # Where the first sight of a future stamp is kept: a reserved row of `scheduler_state`, named
    # after the setting and the exact stamp, with no status. Nothing that reads the table takes it
    # for a job (the loop looks rows up by job name, `recover()` and the doctor only look at
    # `running` rows and the heartbeat). A restart therefore keeps it; a new stamp has a new row.
    @staticmethod
    def _future_row(key: str, stamp: datetime) -> str:
        return f"__future__|{key}|{stamp.isoformat()}"

    def _load_first_seen(self, conn: Any, key: str, stamp: datetime) -> datetime | None:
        try:
            row = conn.execute(f"SELECT last_started_at FROM scheduler_state WHERE job = {_ph(conn)}",
                               (self._future_row(key, stamp),)).fetchone()
            conn.commit()
        except Exception:  # noqa: BLE001 — memory is the fallback
            self._rollback(conn)
            return None
        return _aware(row[0]) if row and row[0] else None

    def _store_first_seen(self, conn: Any, key: str, stamp: datetime, first: datetime) -> None:
        """Remember `first` for this stamp, and forget the rows of this key's older stamps."""
        ph = _ph(conn)
        mine = self._future_row(key, stamp)
        try:
            conn.execute(f"DELETE FROM scheduler_state WHERE job LIKE {ph} AND job != {ph}",
                         (f"__future__|{key}|%", mine))
            conn.execute(f"INSERT INTO scheduler_state (job, last_started_at) VALUES ({ph}, {ph}) "
                         "ON CONFLICT (job) DO NOTHING", (mine, _stamp(conn, first)))
            conn.commit()
        except Exception as exc:  # noqa: BLE001 — memory is the fallback
            self._rollback(conn)
            log.warning("could not store when the future stamp of %s was first seen: %s", key,
                        redact(f"{type(exc).__name__}: {exc}"))

    def _not_before(self, conn: Any, setting: str, now: datetime, *,
                    store: bool = True) -> datetime | None:
        """Occurrences before this moment are not owed: the later of the last change of the
        job's schedule (a reset counts) and of `APP_TIMEZONE` (the same clock time means another
        instant). A stamp ahead of the clock is neither trusted nor ignored (ignoring it could
        start a job at once, trusting it would silence the job): the moment it was first seen
        stands in for it, with one warning. That moment is kept in the database, tied to the
        exact stamp, so a restart does not move it (a host that is on for an hour a day would
        otherwise never catch up); if it cannot be written, this process keeps it in memory."""
        stamps = []
        for key in (setting, "APP_TIMEZONE"):
            stamp = overrides.changed_at(key)
            if stamp is None:
                continue
            if stamp > now:
                seen = (key, stamp.isoformat())
                first = self._future_seen.get(seen)
                if first is None:
                    first = self._load_first_seen(conn, key, stamp)
                    if first is None:
                        first = now
                        log.warning("%s was changed at %s, which is in the future (clock skew?); "
                                    "occurrences before now are ignored, later ones count",
                                    key, stamp.isoformat())
                        try:
                            if store:
                                self._store_first_seen(conn, key, stamp, first)
                        except Exception:  # noqa: BLE001
                            self._rollback(conn)
                    self._future_seen[seen] = first
                stamp = first
            stamps.append(stamp)
        return max(stamps) if stamps else None

    def _tick(self, conn: Any, now: datetime) -> list[str]:
        _heartbeat(conn, now)
        owed = self.due_jobs(conn, now)
        if not owed:
            return []
        if not _acquire(conn, now):
            log.info("another scheduler is running a job, %s skipped this minute",
                     ", ".join(job.name for job in owed))
            return []
        ran: list[str] = []
        try:
            for job in owed:
                self._execute(conn, job)
                ran.append(job.name)
        finally:
            _release(conn)
        return ran

    def tick(self) -> list[str]:
        """One pass: heartbeat, then run what is due, one job at a time. Returns the names run.
        Any database error ends the pass before the next spawn.

        The settings file is read first, so a schedule saved from the page counts at once."""
        overrides.apply()
        conn = self._open()
        if conn is None:
            return []
        try:
            return self._tick(conn, self.clock())
        except Exception as exc:  # noqa: BLE001
            log.error("scheduler error, nothing more is run this minute: %s",
                      redact(f"{type(exc).__name__}: {exc}"))
            self._rollback(conn)
            return []
        finally:
            self._close(conn)

    def run_job(self, name: str) -> int | None:
        """Run one job now, whatever its schedule; returns its exit code (None: no database).
        Raises `Busy` when another scheduler process is running a job."""
        conn = self._open()
        if conn is None:
            return None
        try:
            if not _acquire(conn, self.clock()):
                raise Busy(name)
            try:
                return self._execute(conn, self.jobs[name])
            finally:
                _release(conn)
        finally:
            self._close(conn)

    # -- requests
    def _log_requests_once(self, key: str, text: str) -> None:
        if key not in self._requests_logged:
            self._requests_logged.add(key)
            log.error("job requests: %s", redact(text))

    @contextlib.contextmanager
    def _fresh(self):
        """A new connection for the outcome of a long run; None when the database is down."""
        conn = self._open()
        try:
            yield conn
        finally:
            if conn is not None:
                self._close(conn)

    def poll_requests(self) -> bool:
        """Run the oldest queued request if there is one and no job is running. Returns True
        when one was taken. Quiet while nothing is queued (one short connection, one query, no
        log line); any failure is logged once, and the next try waits for the next tick. It
        never raises for a database problem: the schedule does not depend on it."""
        now = self.clock()
        if self._requests_retry_at is not None and self.monotonic() < self._requests_retry_at:
            return False
        retry = self.monotonic() + TICK_SECONDS
        try:
            conn = self.connect()
        except Exception as exc:  # noqa: BLE001
            self._requests_retry_at = retry
            self._log_requests_once("connect", f"database unreachable: {type(exc).__name__}: {exc}")
            return False
        try:
            if not self._requests_ready:
                if not table_exists(conn, "job_requests"):
                    self._requests_retry_at = retry
                    self._log_requests_once(
                        "table", "table job_requests is missing (migration 016 is not applied): "
                        "requests are off until `docker compose run --rm cli migrate` is run")
                    return False
                self._requests_ready = True
            pending = requests.has_open(conn)
            self._requests_logged.clear()     # it works again: the next failure is news
            if not pending:
                return False
            if not _acquire(conn, now):
                return False          # a job runs: the request waits, quietly
            try:
                # Holding the guard, no request can be running: a `running` row is the leftover
                # of a run whose outcome could not be written. Close it (never rerun it), or
                # every identical request would be answered with its dead id.
                requests.close_stale(conn, now)
                return requests.run_next(conn, self.spawn, self.clock, fresh=self._fresh)
            finally:
                _release(conn)
        except Exception as exc:  # noqa: BLE001
            self._rollback(conn)
            self._requests_ready = False
            self._requests_retry_at = retry
            self._log_requests_once(type(exc).__name__, f"{type(exc).__name__}: {exc}")
            return False
        finally:
            self._close(conn)

    def loop(self) -> int:
        overrides.apply()
        recovered = self.recover()
        for name in self.schedules():
            log.info("scheduled %s: %s", name, schedule_of(self.jobs[name]))
        log.info("scheduler started: schedule every %s seconds, requests every %s seconds",
                 TICK_SECONDS, REQUEST_POLL_SECONDS)
        next_tick = self.monotonic()
        try:
            while True:
                if self.monotonic() >= next_tick:
                    try:
                        # No job starts before the stale runs are closed. Postgres may be slow
                        # to accept connections after a host reboot: retry here, every minute.
                        if not recovered:
                            recovered = self.recover()
                        if recovered:
                            self.tick()
                    except Exception as exc:  # noqa: BLE001 — a bad tick must not stop the loop
                        log.error("tick crashed: %s", redact(f"{type(exc).__name__}: {exc}"),
                                  exc_info=True)
                    # A long job or request delays the next tick, never skips an occurrence:
                    # `due()` looks at the latest one since the last start.
                    next_tick = self.monotonic() + TICK_SECONDS
                took = False
                if recovered:
                    try:
                        took = self.poll_requests()
                    except Exception as exc:  # noqa: BLE001
                        log.error("requests crashed: %s",
                                  redact(f"{type(exc).__name__}: {exc}"), exc_info=True)
                if took:      # more may be queued: look again, unless the schedule is due
                    continue
                wait = next_tick - self.monotonic()
                self.sleep(max(0.0, min(REQUEST_POLL_SECONDS, wait)))
        except KeyboardInterrupt:
            log.info("scheduler stopped")
        return 0
