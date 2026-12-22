"""Operational state readers used by the monthly report and the monitor."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from core import state

SCHEMA = Path(__file__).resolve().parent / "schema_monitor_sqlite.sql"
ZURICH = ZoneInfo("Europe/Zurich")


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("APP_TIMEZONE", "Europe/Zurich")
    monkeypatch.setenv("APP_LANGUAGE", "en")
    monkeypatch.setenv("PROVIDER_ALPIANCSV_ENABLED", "true")
    for other in ("REVOLUTCSV", "BUDDYBANKPDF"):
        monkeypatch.setenv(f"PROVIDER_{other}_ENABLED", "false")
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    yield conn
    conn.close()


def _upload(conn, received_at: str, status: str = "accepted", last_movement: str | None = None):
    conn.execute("INSERT INTO manual_uploads (provider_id, received_at, origin, status, "
                 "http_status, message, last_movement) VALUES (?, ?, 'upload', ?, ?, ?, ?)",
                 ("alpiancsv", received_at, status, 200 if status == "accepted" else 422,
                  "invented message", last_movement))


def test_month_end_cutoff_is_local_midnight(monkeypatch):
    monkeypatch.setenv("APP_TIMEZONE", "Europe/Zurich")
    cutoff = state.month_end_cutoff("2026-11")
    assert cutoff == datetime(2026, 12, 1, tzinfo=ZURICH)
    assert cutoff.utcoffset() is not None
    assert state.month_end_cutoff("2026-12") == datetime(2027, 1, 1, tzinfo=ZURICH)
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    assert state.month_end_cutoff("2026-11") == datetime(2026, 12, 1, tzinfo=timezone.utc)


def test_upload_late_on_last_day_is_incomplete_first_minute_of_next_month_complete(db):
    _upload(db, "2026-11-30T23:30:00+01:00", last_movement="2026-11-29")
    [row] = state.manual_sources_status(db, "2026-11")
    assert row["provider_id"] == "alpiancsv"
    assert row["name"] == "Alpian (CSV statement upload)"
    assert row["complete"] is False
    assert row["last_upload"] == datetime(2026, 11, 30, 23, 30, tzinfo=ZURICH)
    assert row["last_movement"] == date(2026, 11, 29)

    # 00:05 in Zurich, stored in UTC: counts after the local month end
    _upload(db, "2026-11-30T23:05:00+00:00", last_movement="2026-11-30")
    [row] = state.manual_sources_status(db, "2026-11")
    assert row["complete"] is True
    assert row["last_upload"] == datetime(2026, 12, 1, 0, 5, tzinfo=ZURICH)
    assert row["last_movement"] == date(2026, 11, 30)


def test_rejected_upload_does_not_count(db):
    _upload(db, "2026-12-02T10:00:00+01:00", status="rejected")
    [row] = state.manual_sources_status(db, "2026-11")
    assert row["complete"] is False and row["last_upload"] is None


def test_disabled_manual_provider_not_listed(db, monkeypatch):
    monkeypatch.setenv("PROVIDER_ALPIANCSV_ENABLED", "false")
    assert state.manual_sources_status(db, "2026-11") == []


def test_missing_tables_tolerated(monkeypatch):
    monkeypatch.setenv("PROVIDER_ALPIANCSV_ENABLED", "true")
    empty = sqlite3.connect(":memory:")
    assert state.table_exists(empty, "incidents") is False
    assert state.manual_sources_status(empty, "2026-11") is None
    assert state.open_incidents(empty) == []
    assert state.last_monitor_run(empty) is None
    assert state.last_report(empty) is None
    assert state.updated_report_exists(empty, "2026-11") is False


def test_open_incidents_excludes_closed(db):
    db.execute("INSERT INTO incidents (key, title, detail, fix_steps, opened_at, closed_at, "
               "last_seen_at) VALUES ('ingest:ibkr', 'IBKR: token expired', 'd', 'steps', "
               "'2026-12-01T03:10:00+00:00', NULL, '2026-12-02T03:10:00+00:00')")
    db.execute("INSERT INTO incidents (key, title, opened_at, closed_at, last_seen_at) VALUES "
               "('stale:ecb', 'ECB rates stale', '2026-11-20T03:10:00+00:00', "
               "'2026-11-22T03:10:00+00:00', '2026-11-22T03:10:00+00:00')")
    assert state.table_exists(db, "incidents") is True
    [only] = state.open_incidents(db)
    assert only == {"key": "ingest:ibkr", "title": "IBKR: token expired", "detail": "d",
                    "fix_steps": "steps",
                    "opened_at": datetime(2026, 12, 1, 3, 10, tzinfo=timezone.utc)}


def test_last_monitor_run(db):
    assert state.last_monitor_run(db) is None
    db.execute("INSERT INTO monitor_heartbeat (id, last_run_at) VALUES (1, '2026-12-21T08:00:00+00:00')")
    assert state.last_monitor_run(db) == datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)


def test_report_sent_roundtrip(db):
    assert state.last_report(db) is None
    state.record_report_sent(db, "2026-11", "normal", ["alpiancsv"], 2)
    last = state.last_report(db)
    assert (last["month"], last["version"], last["manual_incomplete"], last["open_incidents"]) == \
        ("2026-11", "normal", ["alpiancsv"], 2)
    assert last["sent_at"].tzinfo is not None
    assert state.updated_report_exists(db, "2026-11") is False
    state.record_report_sent(db, "2026-11", "updated", [], 0)
    assert state.updated_report_exists(db, "2026-11") is True
    assert state.updated_report_exists(db, "2026-10") is False
    assert state.last_report(db)["version"] == "updated"
    with pytest.raises(ValueError):
        state.record_report_sent(db, "2026-11", "draft", [], 0)
