"""Today is the day of APP_TIMEZONE, not the day of the container (UTC)."""

import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from core import clock

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("zone, now, day", [
    # half past midnight on 1 January in Rome is still December in UTC
    ("Europe/Rome", datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc), date(2027, 1, 1)),
    # the evening of 31 December in New York is already January in UTC
    ("America/New_York", datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc), date(2026, 12, 31)),
    ("UTC", datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc), date(2026, 12, 31)),
])
def test_today_follows_the_time_zone(monkeypatch, zone, now, day):
    monkeypatch.setenv("APP_TIMEZONE", zone)
    assert clock.today(now) == day


def test_an_unknown_zone_counts_as_utc(monkeypatch):
    monkeypatch.setenv("APP_TIMEZONE", "Mars/Olympus")
    assert clock.today(datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)) == date(2026, 12, 31)


def test_no_module_asks_the_container_for_the_day():
    """`date.today()` answers in the zone of the container: only `core.clock` knows the day."""
    found = []
    for package in ("ai", "analytics", "api", "connectors", "jobs", "monitor", "report"):
        for path in (ROOT / package).rglob("*.py"):
            if "tests" in path.parts:
                continue
            code = re.sub(r'"""[\s\S]*?"""', "", path.read_text(encoding="utf-8"))
            if re.search(r"^[^#\n]*\bdate\.today\(\)", code, re.M):
                found.append(str(path.relative_to(ROOT)))
    assert found == []
