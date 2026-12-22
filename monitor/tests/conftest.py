"""Shared fixtures for the monitor tests: an in-memory SQLite with the monitor tables and the
data tables, a fixed clock and helpers to record runs. Every value is invented."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from core import providers
from core.providers import CheckContext

SCHEMAS = (Path(__file__).resolve().parents[2] / "core" / "tests" / "schema_monitor_sqlite.sql",
           Path(__file__).resolve().parent / "schema_checks_sqlite.sql")
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def now():
    return NOW


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    monkeypatch.delenv("APP_BASE_URL", raising=False)
    conn = sqlite3.connect(":memory:")
    for schema in SCHEMAS:
        conn.executescript(schema.read_text(encoding="utf-8"))
    yield conn
    conn.close()


@pytest.fixture
def enable(monkeypatch):
    """`enable("ibkr", ...)` switches exactly those providers on."""
    def _enable(*ids: str) -> None:
        for provider in providers.registry().values():
            monkeypatch.setenv(provider.enabled_setting, "true" if provider.id in ids else "false")
    return _enable


@pytest.fixture
def ctx(db):
    def _ctx(lang: str = "en", at: datetime = NOW) -> CheckContext:
        return CheckContext(conn=db, now=at, lang=lang)
    return _ctx


def add_job(conn, job: str, started_at: datetime, status: str = "ok", error: str | None = None) -> int:
    cur = conn.execute("INSERT INTO job_runs (job, started_at, finished_at, status, error) "
                       "VALUES (?, ?, ?, ?, ?)",
                       (job, started_at.isoformat(), started_at.isoformat(), status, error))
    return cur.lastrowid


def add_provider_run(conn, job_run_id: int, provider_id: str, status: str, error: str | None = None):
    conn.execute("INSERT INTO provider_runs (job_run_id, provider_id, status, exit_code, error) "
                 "VALUES (?, ?, ?, ?, ?)", (job_run_id, provider_id, status,
                                             0 if status == "ok" else 1, error))


def add_account(conn, source: str, name: str, institution: str | None = None,
                fetched: str | None = None) -> int:
    cur = conn.execute("INSERT INTO accounts (source, name, institution, ultimo_fetch) "
                       "VALUES (?, ?, ?, ?)", (source, name, institution, fetched))
    return cur.lastrowid
