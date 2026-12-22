"""Run records: error extraction, partial marker, fail-soft writers, redaction canary."""

from __future__ import annotations

import logging
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

from core import jobs
from core.tests.pglike import PgLikeConnection

SCHEMA = Path(__file__).resolve().parent / "schema_monitor_sqlite.sql"
STARTED = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    yield conn
    conn.close()


@pytest.fixture(autouse=True)
def _reset_warning():
    jobs._warned = False
    yield
    jobs._warned = False


def test_extract_error_takes_ibkr_error_line():
    lines = [
        "2026-12-01 03:00:01,000 INFO connectors.ibkr: Fetch IBKR...",
        "2026-12-01 03:00:02,000 ERROR connectors.ibkr: Fetch IBKR fallito: [1012] Token has expired",
        "2026-12-01 03:00:02,100 INFO connectors.ibkr: done",
    ]
    assert "[1012] Token has expired" in jobs.extract_error(lines)


def test_extract_error_ignores_a_code_that_contains_error():
    lines = ["WARNING connectors.x: account 1: temporary bank error (HTTP 400 ASPSP_ERROR).",
             "ERROR connectors.x: write failed: migration missing"]
    assert jobs.extract_error(lines) == "ERROR connectors.x: write failed: migration missing"
    assert jobs.extract_error(lines[:1]) is None


def test_extract_error_traceback_last_line():
    lines = [
        "starting",
        "Traceback (most recent call last):",
        '  File "x.py", line 3, in <module>',
        "    boom()",
        "RuntimeError: the box is empty",
        "[2026-12-01T03:00:00Z] later log line",
    ]
    assert jobs.extract_error(lines) == "RuntimeError: the box is empty"


def test_extract_error_combines_error_line_and_traceback():
    lines = ["ERROR connectors.x: failed", "Traceback (most recent call last):",
             '  File "x.py", line 1', "ValueError: bad value"]
    assert jobs.extract_error(lines) == "ERROR connectors.x: failed | ValueError: bad value"


def test_extract_error_nothing_found():
    assert jobs.extract_error(["INFO all fine", "WARNING careful"]) is None
    assert jobs.extract_error([]) is None


def test_format_and_extract_partial_roundtrip():
    line = jobs.format_partial(2, 5, ["HTTP 429", "HTTP 400"])
    assert line == "PROVIDER_PARTIAL skipped=2 total=5 reasons=HTTP 400 x1, HTTP 429 x1"
    assert jobs.format_partial(3, 3, ["HTTP 400"] * 3) == \
        "PROVIDER_PARTIAL skipped=3 total=3 reasons=HTTP 400 x3"
    found = jobs.extract_partial(["INFO x", f"2026-12-01 {line}", "INFO y"])
    assert found == f"2026-12-01 {line}".split("2026-12-01 ", 1)[1]
    assert jobs.extract_partial(["INFO nothing"]) is None


def test_record_job_run_writes_row(db):
    run_id = jobs.record_job_run("ingest", STARTED, "failed", "boom", conn=db)
    row = db.execute("SELECT id, job, started_at, finished_at, status, error FROM job_runs").fetchone()
    assert row[0] == run_id and row[1:2] == ("ingest",) and row[4:] == ("failed", "boom")
    assert row[2] == STARTED.isoformat() and row[3] is not None


def test_record_job_run_db_down_does_not_raise(monkeypatch, caplog):
    def boom():
        raise RuntimeError("connection refused")

    monkeypatch.setattr(jobs, "_open_postgres", boom)
    with caplog.at_level(logging.WARNING, logger="core.jobs"):
        assert jobs.record_job_run("ingest", STARTED, "ok") is None
        assert jobs.record_job_run("ingest", STARTED, "ok") is None
        assert jobs.record_provider_runs(1, [("ecb", "ok", 0, None)]) is None
    assert len([r for r in caplog.records if r.name == "core.jobs"]) == 1  # logged once


def test_record_job_run_bad_status_does_not_raise(db):
    assert jobs.record_job_run("ingest", STARTED, "maybe", conn=db) is None
    assert db.execute("SELECT count(*) FROM job_runs").fetchone()[0] == 0


def test_record_provider_runs_writes_rows_including_partial(db):
    run_id = jobs.record_job_run("ingest", STARTED, "ok", conn=db)
    jobs.record_provider_runs(run_id, [
        ("ecb", "ok", 0, None),
        ("enablebanking", "partial", 0, "PROVIDER_PARTIAL skipped=1 total=4 reasons=HTTP 400 x1"),
        ("ibkr", "failed", 1, "ERROR x"),
        ("benchmark", "skipped", None, None),
        ("alpiancsv", "disabled", None, None),
    ], conn=db)
    rows = db.execute("SELECT provider_id, status, exit_code, error FROM provider_runs ORDER BY id").fetchall()
    assert [r[:2] for r in rows] == [("ecb", "ok"), ("enablebanking", "partial"), ("ibkr", "failed"),
                                     ("benchmark", "skipped"), ("alpiancsv", "disabled")]
    assert rows[1][3].startswith("PROVIDER_PARTIAL skipped=1")


def test_record_provider_runs_on_a_psycopg_connection(db):
    """psycopg 3 connections have no `executemany` (only cursors do): on Postgres the rows were
    silently dropped (fail-soft), so the monitor never saw which provider failed."""
    pg = PgLikeConnection(db)
    run_id = jobs.record_job_run("ingest", STARTED, "failed", "steps failed: ibkr", conn=pg)
    jobs.record_provider_runs(run_id, [("ecb", "ok", 0, None),
                                       ("ibkr", "failed", 1, "ERROR [1012] Token has expired")], conn=pg)
    rows = db.execute("SELECT job_run_id, provider_id, status FROM provider_runs ORDER BY id").fetchall()
    assert rows == [(run_id, "ecb", "ok"), (run_id, "ibkr", "failed")]


def test_recorded_error_is_redacted(db, monkeypatch):
    """Canary: a registered secret value and a UUID inside an error text never reach the row."""
    monkeypatch.setenv("IBKR_FLEX_TOKEN", "canary-secret-8841")
    uid = "123e4567-e89b-12d3-a456-426614174000"
    error = f"ERROR fetch failed with canary-secret-8841 for {uid} at https://x.test/a?token=zzz"
    run_id = jobs.record_job_run("ingest", STARTED, "failed", error, conn=db)
    jobs.record_provider_runs(run_id, [("ibkr", "failed", 1, error)], conn=db)
    stored = [r[0] for r in db.execute("SELECT error FROM job_runs UNION ALL SELECT error FROM provider_runs")]
    assert len(stored) == 2
    for text in stored:
        assert "canary-secret-8841" not in text and uid not in text and "token=zzz" not in text


def test_recorded_wrapper_records_exit_code(db):
    assert jobs.recorded("gate-x", lambda: 1, conn=db) == 1
    assert jobs.recorded("gate-x", lambda: 0, conn=db) == 0
    with pytest.raises(ValueError):
        jobs.recorded("gate-x", lambda: (_ for _ in ()).throw(ValueError("bad input")), conn=db)
    rows = db.execute("SELECT job, status, error FROM job_runs ORDER BY id").fetchall()
    assert rows == [("gate-x", "failed", "exit code 1"), ("gate-x", "ok", None),
                    ("gate-x", "failed", "ValueError: bad input")]


def test_recorded_disabled_records_nothing(db):
    assert jobs.recorded("gate-x", lambda: 1, conn=db, enabled=False) == 1
    assert db.execute("SELECT count(*) FROM job_runs").fetchone()[0] == 0


PG_DSN = os.environ.get("PG_TEST_ADMIN_DSN", "").strip()
MIGRATION = Path(__file__).resolve().parents[2] / "db" / "migrations" / "014-monitor.sql"


@pytest.mark.skipif(not PG_DSN, reason="PG_TEST_ADMIN_DSN not set: Postgres run skipped here")
def test_job_and_provider_runs_on_real_postgres():
    psycopg = pytest.importorskip("psycopg")
    name = f"test_jobs_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(PG_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        with psycopg.connect(PG_DSN.rsplit("/", 1)[0] + "/" + name) as conn:
            conn.execute(MIGRATION.read_text(encoding="utf-8"))
            run_id = jobs.record_job_run("ingest", STARTED, "failed", "steps failed: ibkr", conn=conn)
            jobs.record_provider_runs(run_id, [("ecb", "ok", 0, None),
                                               ("ibkr", "failed", 1, "ERROR [1012] Token has expired")],
                                      conn=conn)
            rows = conn.execute("SELECT provider_id, status FROM provider_runs ORDER BY id").fetchall()
            assert rows == [("ecb", "ok"), ("ibkr", "failed")]
    finally:
        with psycopg.connect(PG_DSN, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}"')


def test_reasons_are_read_back_from_both_kinds_of_line():
    why = ["HTTP 400 ASPSP_ERROR", "HTTP 403", "HTTP 403"]
    assert jobs.parse_reasons(jobs.format_partial(3, 5, why)) == {"HTTP 403": 2, "HTTP 400 ASPSP_ERROR": 1}
    failed = f"10:00 ERROR connectors: no account {jobs.format_reasons(why)} | ValueError: x"
    assert jobs.parse_reasons(failed) == {"HTTP 403": 2, "HTTP 400 ASPSP_ERROR": 1}
    assert jobs.parse_reasons("ERROR something else") == {} == jobs.parse_reasons(None)
