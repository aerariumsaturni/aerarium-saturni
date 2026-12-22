"""Shared fixtures: an in-memory SQLite with the monitor schema (scheduler_state, job_runs),
a controllable clock and a fake spawner. Every value is invented."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SCHEMA = Path(__file__).resolve().parents[2] / "core" / "tests" / "schema_monitor_sqlite.sql"
START = datetime(2026, 12, 21, 6, 0, tzinfo=timezone.utc)
ALL_SCHEDULES = ("SCHEDULE_INGEST", "SCHEDULE_BACKUP", "SCHEDULE_GATE_PAYPAL",
                 "SCHEDULE_GATE_CASH", "SCHEDULE_GATE_FX", "SCHEDULE_REPORT")


class Clock:
    def __init__(self, now: datetime = START):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


class Spawner:
    """Records `(job, argv)`; `codes` maps job name to the exit code to return (default 0);
    `during` is called while the job "runs" (to look at the database or move the clock)."""

    def __init__(self, clock: Clock | None = None):
        self.calls: list[tuple[str, list[str]]] = []
        self.codes: dict[str, int] = {}
        self.during = None
        self.clock = clock
        self.runtimes: dict[str, timedelta] = {}

    def __call__(self, name, argv, timeout, env=None):
        self.env = env
        self.calls.append((name, list(argv)))
        if self.during:
            self.during(name)
        if self.clock and name in self.runtimes:
            self.clock.now += self.runtimes[name]
        return self.codes.get(name, 0)

    @property
    def names(self):
        return [name for name, _ in self.calls]


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)          # no `secrets/` of a real install in reach
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    monkeypatch.setenv("APP_LANGUAGE", "en")
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    yield conn
    conn.close()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def spawner(clock):
    return Spawner(clock)


@pytest.fixture
def only(monkeypatch):
    """`only("ingest-setting", ...)`: keep those schedules from the default, disable the rest."""
    def _only(**schedules: str) -> None:
        for key in ALL_SCHEDULES:
            monkeypatch.setenv(key, "")
        for key, value in schedules.items():
            monkeypatch.setenv(key, value)
    return _only


@pytest.fixture
def overrides_clock(clock, monkeypatch):
    """`core.overrides.save` stamps `changed_at` with the injected clock, not the wall clock."""
    from core import overrides

    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.now if tz is None else clock.now.astimezone(tz)

    monkeypatch.setattr(overrides, "datetime", _Frozen)
