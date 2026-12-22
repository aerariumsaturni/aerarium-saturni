"""The "a job is running" guard: one Postgres session advisory lock for the whole stack.

The scheduler holds it while it runs a job or a request. `jobs/run_ingestion.py` started by hand
takes it for its whole run (so it never overlaps a scheduled job), unless the scheduler started
it: the scheduler sets `HELD_VAR` in the environment of its own children only.

The lock lives on a database connection: it is released when `unlock` is called or the
connection closes, whichever comes first. SQLite (the tests' twin of the schema) has no such
lock: there the functions say "taken" and do nothing."""

from __future__ import annotations

import contextlib
import os
from typing import Any, Iterator

from core.db import is_sqlite

# Arbitrary constant for pg_try_advisory_lock: one job at a time across every process
# (the scheduler loop, `--run`, a manual ingestion) that talks to this database.
LOCK_KEY = 0x41455241

# Set to "1" by the scheduler in the environment of the jobs it spawns: they run under its lock.
HELD_VAR = "AERARIUM_JOB_LOCK_HELD"
# Set to "1" by the scheduler for a run asked from the settings page (`scheduler/requests.py`): a
# connector must then refuse to call a bank whose access it cannot record.
REQUESTED_VAR = "AERARIUM_REQUESTED"
# Exit code of a job that did not start because another one is running (EX_TEMPFAIL).
BUSY_EXIT = 75


def held_by_parent(environ: Any = None) -> bool:
    """True when this process was started by the scheduler, which holds the lock for it."""
    return (os.environ if environ is None else environ).get(HELD_VAR) == "1"


def try_lock(conn: Any) -> bool:
    """Try to take the lock on `conn` without waiting. Raises when the database fails."""
    if is_sqlite(conn):
        return True
    row = conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()
    conn.commit()
    return bool(row[0])


def unlock(conn: Any) -> None:
    """Release the lock; never raises (closing the connection releases it anyway)."""
    if is_sqlite(conn):
        return
    try:
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_KEY,))
        conn.commit()
    except Exception:  # noqa: BLE001
        pass


@contextlib.contextmanager
def job_lock(conn: Any) -> Iterator[bool]:
    """`with job_lock(conn) as got:` — `got` says whether the lock was taken; it is released on
    exit only when it was."""
    got = try_lock(conn)
    try:
        yield got
    finally:
        if got:
            unlock(conn)
