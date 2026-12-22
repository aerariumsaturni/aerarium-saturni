"""The bank access quota (PSD2: about 4 a day per bank) and its log, table `bank_accesses`.

An access is one pass over one bank's accounts, whoever makes it. It is recorded, and committed,
before the bank is called: a crash can only count an access too many. Banks are stored by slug;
the functions take a slug or a name.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from core.db import pg_conninfo
from core.jobs import _ph, _stamp
from core.state import _aware

from .banks import slug

DAILY_LIMIT = 4
# 23 hours, not 24: the daily run starts a few seconds after the hour, and with 24 the run of the
# day before would still count.
WINDOW = timedelta(hours=23)
RUN = 2   # accesses to set aside for one run: the run and its one retry


class NotRecorded(RuntimeError):
    """The access could not be written, so the bank must not be called."""


def connect() -> Any:
    import psycopg

    return psycopg.connect(**pg_conninfo(), connect_timeout=10)


def record(conn: Any, bank: str, kind: str, at: datetime) -> None:
    """Write one access and commit. Raises `NotRecorded` if it cannot: then do not call the bank.
    `kind`: `ingest`, `retry`, `manual` or `consent`."""
    try:
        ph = _ph(conn)
        conn.execute(f"INSERT INTO bank_accesses (bank, at, kind) VALUES ({ph}, {ph}, {ph})",
                     (slug(bank), _stamp(conn, at.astimezone(timezone.utc)), kind))
        conn.commit()
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, there is no record
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise NotRecorded(f"bank access not recorded ({type(exc).__name__})") from None


def next_manual(conn: Any, bank: str, now: datetime,
                next_scheduled: datetime | None) -> datetime | None:
    """None if a manual update may run now, else when it may.

    It may when the last `WINDOW` has room for it, and when the next scheduled run will still
    find room for itself. The answer after a scheduled run counts that run once: ask again then."""
    if next_scheduled is not None:
        next_scheduled = max(now, next_scheduled)       # overdue: it can start at any moment
    ph = _ph(conn)
    rows = conn.execute(f"SELECT at FROM bank_accesses WHERE bank = {ph} AND at > {ph} "
                        "ORDER BY at", (slug(bank), _stamp(conn, (now - WINDOW).astimezone(timezone.utc))))
    past = sorted(at for at in (_aware(row[0]) for row in rows.fetchall()) if at <= now)

    def room_at(earliest: datetime, allowed: int) -> datetime:
        """From when at most `allowed` of the past accesses are still in the window."""
        if len(past) <= allowed:
            return earliest
        return max(earliest, past[-(allowed + 1)] + WINDOW)

    when = room_at(now, DAILY_LIMIT - RUN)
    if next_scheduled is not None:
        in_its_window = sum(at > next_scheduled - WINDOW for at in past)
        if in_its_window + RUN + RUN > DAILY_LIMIT or when > next_scheduled:
            after = max(next_scheduled, now + timedelta(minutes=1))
            when = room_at(after, DAILY_LIMIT - RUN - 1)
    return None if when <= now else when
