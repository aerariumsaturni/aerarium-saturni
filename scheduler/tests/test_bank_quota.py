"""The one place that says when a bank may be updated: used by the page and by the scheduler just
before a run. Banks and times are invented."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from core import overrides
from scheduler import requests

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)


@pytest.fixture
def two_banks(db, tmp_path, monkeypatch, settings_folder, clock):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "eb_session.json").write_text(json.dumps({
        "account_uids": ["a", "b"], "banche": {"Example Bank": {"account_uids": ["a"]},
                                               "Other Bank": {"account_uids": ["b"]}}}), encoding="utf-8")
    for key in ("SCHEDULE_INGEST", "INGESTION_SKIP", "ENABLEBANKING_BANKS_OFF"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PROVIDER_ENABLEBANKING_ENABLED", "true")
    clock.now = NOW
    return db


def access(db, bank, *times):
    for when in times:
        db.execute("INSERT INTO bank_accesses (bank, at, kind) VALUES (?, ?, 'ingest')",
                   (bank, when.isoformat()))


def outcome(db, spawner, clock, job, params):
    request_id = requests.enqueue(db, job, params)
    requests.run_next(db, spawner, clock)
    done = requests.get(db, request_id)
    return done["status"], done["detail"]


ALL = [("ingest-bank", {"bank": "example-bank"}), ("ingest-all", {}),
       ("ingest-provider", {"provider": "enablebanking"})]


@pytest.mark.parametrize("job, params", ALL)
def test_a_run_over_the_quota_is_refused_with_the_time(two_banks, spawner, clock, job, params):
    access(two_banks, "example-bank", at(22, 7), at(22, 10))
    status, detail = outcome(two_banks, spawner, clock, job, params)
    assert status == "refused" and "Dec 23, 2026 07:00" in detail
    assert spawner.calls == []


@pytest.mark.parametrize("job, params", ALL)
def test_a_run_within_the_quota_goes(two_banks, spawner, clock, job, params):
    access(two_banks, "example-bank", at(22, 7))
    assert outcome(two_banks, spawner, clock, job, params)[0] == "ok"


def test_only_the_banks_that_would_be_called_count(two_banks, spawner, clock, monkeypatch):
    access(two_banks, "other-bank", at(22, 7), at(22, 10))
    assert outcome(two_banks, spawner, clock, "ingest-bank", {"bank": "example-bank"})[0] == "ok"
    assert outcome(two_banks, spawner, clock, "ingest-provider", {"provider": "ecb"})[0] == "ok"
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "other-bank")
    assert outcome(two_banks, spawner, clock, "ingest-all", {})[0] == "ok"
    status, detail = outcome(two_banks, spawner, clock, "ingest-bank", {"bank": "other-bank"})
    assert status == "refused" and "off" in detail


def test_the_next_scheduled_run(two_banks, monkeypatch):
    from scheduler.bank_quota import next_ingest
    assert next_ingest(two_banks, NOW) == at(23, 7)
    monkeypatch.setenv("APP_TIMEZONE", "Europe/Rome")
    assert next_ingest(two_banks, NOW) == at(23, 6)
    for key, value in (("SCHEDULE_INGEST", ""), ("SCHEDULE_INGEST", "nonsense"),
                       ("INGESTION_SKIP", "enablebanking"), ("PROVIDER_ENABLEBANKING_ENABLED", "false")):
        with monkeypatch.context() as m:
            m.setenv(key, value)
            assert next_ingest(two_banks, NOW) is None, key


def test_a_run_that_is_owed_counts_as_now(two_banks):
    """The scheduler was down at 07:00: it will start the daily run within a minute."""
    from scheduler.bank_quota import available_at, next_ingest
    two_banks.execute("INSERT INTO scheduler_state (job, last_started_at) VALUES ('ingest', ?)",
                      (at(21, 7).isoformat(),))
    assert next_ingest(two_banks, NOW) == NOW
    access(two_banks, "example-bank", at(21, 20))
    assert available_at(two_banks, "ingest-bank", {"bank": "example-bank"}, NOW) > NOW
    two_banks.execute("UPDATE scheduler_state SET last_started_at = ?", (at(22, 7).isoformat(),))
    assert available_at(two_banks, "ingest-bank", {"bank": "example-bank"}, NOW) is None


def test_a_schedule_just_changed_owes_nothing(two_banks, overrides_clock, clock):
    from scheduler.bank_quota import next_ingest
    two_banks.execute("INSERT INTO scheduler_state (job, last_started_at) VALUES ('ingest', ?)",
                      (at(22, 7).isoformat(),))
    overrides.save({"SCHEDULE_INGEST": "0 11 * * *"})
    overrides.apply()
    assert next_ingest(two_banks, NOW) == at(23, 11)


def test_without_the_table_nothing_is_run(two_banks, spawner, clock):
    two_banks.execute("DROP TABLE bank_accesses")
    assert outcome(two_banks, spawner, clock, "ingest-bank", {"bank": "example-bank"})[0] == "failed"
    assert spawner.calls == []


def test_find_open(two_banks, spawner, clock):
    params = {"bank": "example-bank"}
    assert requests.find_open(two_banks, "ingest-bank", params) is None
    first = requests.enqueue(two_banks, "ingest-bank", params, now=NOW - timedelta(minutes=1))
    assert requests.find_open(two_banks, "ingest-bank", params) == first
    requests.run_next(two_banks, spawner, clock)
    assert requests.find_open(two_banks, "ingest-bank", params) is None


@pytest.mark.parametrize("schedule, promised", [
    ("0 7,19 * * *", None), ("0 */4 * * *", None), ("*/5 * * * *", None),
    ("0 7 * * *", at(23, 7)),
    ("0 7,19 * * 1-5", at(25, 19)),          # 22 December 2026 is a Tuesday: free at the weekend
])
def test_a_schedule_with_no_room_promises_no_time(two_banks, spawner, clock, monkeypatch, schedule, promised):
    from scheduler.bank_quota import NEVER, available_at
    monkeypatch.setenv("SCHEDULE_INGEST", schedule)
    access(two_banks, "example-bank", at(22, 7), at(22, 11))
    params = {"bank": "example-bank"}
    assert available_at(two_banks, "ingest-bank", params, NOW) == (promised or NEVER)
    status, detail = outcome(two_banks, spawner, clock, "ingest-bank", params)
    assert status == "refused" and ("2026" in detail) == bool(promised)
    assert "schedule" in detail if promised is None else True
