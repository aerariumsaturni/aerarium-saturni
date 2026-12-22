"""Migration 014 (monitor state tables): SQLite twin, column parity, constraints."""

from __future__ import annotations

import os
import re
import sqlite3
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "db" / "migrations" / "014-monitor.sql"
ROLLBACK = ROOT / "db" / "migrations" / "rollback" / "014-monitor-rollback.sql"
SQLITE_SCHEMA = Path(__file__).resolve().parent / "schema_monitor_sqlite.sql"
TABLES = {"incidents", "job_runs", "provider_runs", "manual_uploads", "reports_sent",
          "monitor_heartbeat"}
NOT_COLUMNS = {"PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "CONSTRAINT"}


def _columns(sql: str) -> dict[str, list[str]]:
    """Table -> column names, from `CREATE TABLE IF NOT EXISTS t ( ... );` blocks."""
    out: dict[str, list[str]] = {}
    for table, body in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\);", sql, re.S):
        names = []
        for line in body.splitlines():
            line = line.split("--")[0].strip()
            word = line.split(" ")[0] if line else ""
            if word and word.upper() not in NOT_COLUMNS and re.fullmatch(r"\w+", word):
                names.append(word)
        out[table] = names
    return out


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SQLITE_SCHEMA.read_text(encoding="utf-8"))
    yield conn
    conn.close()


def test_sqlite_schema_creates_six_tables(db):
    names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert TABLES <= names


def test_migration_and_sqlite_schema_declare_same_columns():
    migration = _columns(MIGRATION.read_text(encoding="utf-8"))
    sqlite = _columns(SQLITE_SCHEMA.read_text(encoding="utf-8"))
    schema = _columns((ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))
    assert set(migration) == TABLES
    for table in TABLES:
        assert migration[table] == sqlite[table], table
        assert migration[table] == schema[table], table
    assert migration["incidents"][:3] == ["id", "key", "title"]


def test_migration_is_additive_and_transactional():
    sql = MIGRATION.read_text(encoding="utf-8")
    body = "\n".join(line.split("--")[0] for line in sql.splitlines())
    assert body.count("BEGIN;") == 1 and body.count("COMMIT;") == 1
    assert not re.search(r"\b(DROP|DELETE|UPDATE|ALTER)\b", body, re.I)
    assert body.count("CREATE TABLE ") == body.count("CREATE TABLE IF NOT EXISTS")
    rollback = ROLLBACK.read_text(encoding="utf-8")
    for table in TABLES:
        assert f"DROP TABLE IF EXISTS {table}" in rollback


def _open(db, key, opened="2026-12-01T08:00:00+00:00"):
    db.execute("INSERT INTO incidents (key, title, opened_at, last_seen_at) VALUES (?, ?, ?, ?)",
               (key, "IBKR: token expired", opened, opened))


def test_one_open_incident_per_key(db):
    _open(db, "ingest:ibkr")
    with pytest.raises(sqlite3.IntegrityError):
        _open(db, "ingest:ibkr")
    db.execute("UPDATE incidents SET closed_at = '2026-12-02T08:00:00+00:00' WHERE key = 'ingest:ibkr'")
    _open(db, "ingest:ibkr", "2026-12-03T08:00:00+00:00")  # reopening = a new row
    _open(db, "stale:ecb")
    assert db.execute("SELECT count(*) FROM incidents WHERE key = 'ingest:ibkr'").fetchone()[0] == 2
    row = db.execute("SELECT misses, alert_type FROM incidents WHERE key = 'stale:ecb'").fetchone()
    assert row == (0, "source_broken")


@pytest.mark.parametrize("sql,params", [
    ("INSERT INTO job_runs (job, started_at, status) VALUES (?, ?, ?)",
     ("ingest", "2026-12-01T03:00:00+00:00", "maybe")),
    ("INSERT INTO provider_runs (job_run_id, provider_id, status) VALUES (?, ?, ?)",
     (1, "ibkr", "crashed")),
    ("INSERT INTO manual_uploads (provider_id, received_at, origin, status) VALUES (?, ?, ?, ?)",
     ("alpiancsv", "2026-12-01T09:00:00+00:00", "email", "accepted")),
    ("INSERT INTO manual_uploads (provider_id, received_at, origin, status) VALUES (?, ?, ?, ?)",
     ("alpiancsv", "2026-12-01T09:00:00+00:00", "upload", "pending")),
    ("INSERT INTO reports_sent (month, sent_at, version) VALUES (?, ?, ?)",
     ("2026-11", "2026-12-01T07:00:00+00:00", "draft")),
    ("INSERT INTO monitor_heartbeat (id, last_run_at) VALUES (?, ?)",
     (2, "2026-12-01T07:00:00+00:00")),
    ("INSERT INTO incidents (key, title, opened_at, last_seen_at, misses) VALUES (?, ?, ?, ?, ?)",
     ("k", "t", "2026-12-01T07:00:00+00:00", "2026-12-01T07:00:00+00:00", -1)),
])
def test_enum_checks_reject_unknown_values(db, sql, params):
    db.execute("INSERT INTO job_runs (id, job, started_at, status) VALUES "
               "(1, 'ingest', '2026-12-01T03:00:00+00:00', 'ok')")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(sql, params)


def test_valid_rows_accepted(db):
    db.execute("INSERT INTO job_runs (job, started_at, finished_at, status, error) VALUES "
               "('ingest', '2026-12-01T03:00:00+00:00', '2026-12-01T03:05:00+00:00', 'failed', 'x')")
    job_id = db.execute("SELECT id FROM job_runs").fetchone()[0]
    for status in ("ok", "failed", "skipped", "disabled", "partial"):
        db.execute("INSERT INTO provider_runs (job_run_id, provider_id, status, exit_code) "
                   "VALUES (?, ?, ?, ?)", (job_id, f"p-{status}", status, 0))
    db.execute("INSERT INTO manual_uploads (provider_id, received_at, origin, status, http_status, "
               "message, rows, new_rows, last_movement) VALUES "
               "('alpiancsv', '2026-12-01T09:00:00+00:00', 'inbox', 'accepted', 200, 'ok', 10, 3, "
               "'2026-11-30')")
    db.execute("INSERT INTO reports_sent (month, sent_at, version, manual_incomplete, "
               "open_incidents) VALUES ('2026-11', '2026-12-01T07:00:00+00:00', 'updated', "
               "'[\"alpiancsv\"]', 2)")
    db.execute("INSERT INTO monitor_heartbeat (id, last_run_at) VALUES (1, '2026-12-01T07:00:00+00:00')")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO provider_runs (job_run_id, provider_id, status) VALUES (999, 'x', 'ok')")


def test_provider_runs_status_partial_is_declared_everywhere(db):
    """`partial` (ran, exit 0, part of the work skipped) is the value the monitor treats as an incident."""
    for path in (MIGRATION, SQLITE_SCHEMA, ROOT / "db" / "schema.sql"):
        sql = path.read_text(encoding="utf-8")
        assert "'ok', 'failed', 'skipped', 'disabled', 'partial'" in sql, path.name
    db.execute("INSERT INTO job_runs (id, job, started_at, status) VALUES "
               "(1, 'ingest', '2026-12-01T03:00:00+00:00', 'ok')")
    db.execute("INSERT INTO provider_runs (job_run_id, provider_id, status, exit_code, error) "
               "VALUES (1, 'enablebanking', 'partial', 0, 'PROVIDER_PARTIAL skipped=1 total=3')")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO provider_runs (job_run_id, provider_id, status) "
                   "VALUES (1, 'enablebanking', 'partially')")


PG_DSN = os.environ.get("PG_TEST_ADMIN_DSN", "").strip()


@pytest.mark.skipif(not PG_DSN, reason="PG_TEST_ADMIN_DSN not set: Postgres run skipped here")
def test_migration_014_twice_and_rollback_on_postgres():
    psycopg = pytest.importorskip("psycopg")
    name = f"test_migr014_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(PG_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        with psycopg.connect(PG_DSN.rsplit("/", 1)[0] + "/" + name, autocommit=True) as c:
            sql = MIGRATION.read_text(encoding="utf-8")
            c.execute(sql)
            c.execute(sql)
            found = {r[0] for r in c.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
            assert TABLES <= found
            c.execute(ROLLBACK.read_text(encoding="utf-8"))
            found = {r[0] for r in c.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
            assert not TABLES & found
    finally:
        with psycopg.connect(PG_DSN, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}"')
