"""Readers (and the one report writer) of the monitor's state tables (migration 014).

Every reader tolerates a database without those tables: it checks `table_exists`
first, so it never runs a failing SELECT inside a Postgres transaction. Works on
psycopg and sqlite3 connections (tests); timestamps come back timezone-aware.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from core import providers, settings
from core.db import is_sqlite as _is_sqlite
from core.i18n import t

REPORT_VERSIONS = ("normal", "updated")


def _ph(conn: Any) -> str:
    return "?" if _is_sqlite(conn) else "%s"


def table_exists(conn: Any, name: str) -> bool:
    if _is_sqlite(conn):
        row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                           (name,)).fetchone()
        return row is not None
    row = conn.execute("SELECT to_regclass(%s) IS NOT NULL", (name,)).fetchone()
    return bool(row and row[0])


def _aware(value: Any) -> datetime | None:
    """Timestamp from the driver (datetime or ISO text) as an aware datetime (naive = UTC)."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _date(value: Any) -> date | None:
    if value is None or isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    return date.fromisoformat(str(value)[:10])


def month_end_cutoff(month: str) -> datetime:
    """Midnight of the first day after `month` (`YYYY-MM`) in `APP_TIMEZONE`, aware."""
    year, mon = (int(part) for part in month.split("-")[:2])
    year, mon = (year + 1, 1) if mon == 12 else (year, mon + 1)
    return datetime(year, mon, 1, tzinfo=ZoneInfo(settings.get("APP_TIMEZONE")))


def manual_sources_status(conn: Any, month: str) -> list[dict] | None:
    """One dict per enabled manual provider: `provider_id`, `name`, `last_upload`,
    `last_movement`, `complete` (an accepted upload after the month end).
    `None` when the `manual_uploads` table doesn't exist."""
    if not table_exists(conn, "manual_uploads"):
        return None
    cutoff = month_end_cutoff(month)
    out = []
    for provider in providers.enabled():
        if provider.kind != "manual":
            continue
        rows = conn.execute(
            f"SELECT received_at, last_movement FROM manual_uploads "
            f"WHERE provider_id = {_ph(conn)} AND status = 'accepted'",
            (provider.id,)).fetchall()
        received = [_aware(r[0]) for r in rows]
        movements = [_date(r[1]) for r in rows if r[1] is not None]
        tz = cutoff.tzinfo
        out.append({
            "provider_id": provider.id,
            "name": t(provider.name_key),
            "last_upload": max(received).astimezone(tz) if received else None,
            "last_movement": max(movements) if movements else None,
            "complete": any(r >= cutoff for r in received),
        })
    return out


def open_incidents(conn: Any) -> list[dict]:
    """Open incidents (`key`, `title`, `detail`, `fix_steps`, `opened_at`), oldest first."""
    if not table_exists(conn, "incidents"):
        return []
    rows = conn.execute("SELECT key, title, detail, fix_steps, opened_at FROM incidents "
                        "WHERE closed_at IS NULL ORDER BY id").fetchall()
    return [{"key": r[0], "title": r[1], "detail": r[2], "fix_steps": r[3],
             "opened_at": _aware(r[4])} for r in rows]


def last_monitor_run(conn: Any) -> datetime | None:
    if not table_exists(conn, "monitor_heartbeat"):
        return None
    row = conn.execute("SELECT last_run_at FROM monitor_heartbeat WHERE id = 1").fetchone()
    return _aware(row[0]) if row else None


def record_report_sent(conn: Any, month: str, version: str, manual_incomplete: list[str],
                       open_incidents: int) -> None:
    """Record a delivered monthly report and commit. Raises on database errors:
    callers that must not fail wrap it."""
    if version not in REPORT_VERSIONS:
        raise ValueError(f"version must be one of {REPORT_VERSIONS}, not {version!r}")
    now = datetime.now(timezone.utc)
    ph = _ph(conn)
    conn.execute(
        f"INSERT INTO reports_sent (month, sent_at, version, manual_incomplete, open_incidents) "
        f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph})",
        (month, now.isoformat() if _is_sqlite(conn) else now, version,
         json.dumps(list(manual_incomplete)), int(open_incidents)))
    conn.commit()


def last_report(conn: Any) -> dict | None:
    """The most recently recorded report, or `None`."""
    if not table_exists(conn, "reports_sent"):
        return None
    row = conn.execute("SELECT month, sent_at, version, manual_incomplete, open_incidents "
                       "FROM reports_sent ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return None
    flagged = row[3] if isinstance(row[3], list) else json.loads(row[3] or "[]")
    return {"month": row[0], "sent_at": _aware(row[1]), "version": row[2],
            "manual_incomplete": flagged, "open_incidents": row[4]}


def updated_report_exists(conn: Any, month: str) -> bool:
    if not table_exists(conn, "reports_sent"):
        return False
    row = conn.execute(f"SELECT 1 FROM reports_sent WHERE month = {_ph(conn)} "
                       f"AND version = 'updated'", (month,)).fetchone()
    return row is not None
