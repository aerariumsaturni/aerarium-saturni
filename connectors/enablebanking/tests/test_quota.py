"""The bank access quota: 4 a day, each run counted with its one retry."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from connectors.enablebanking import quota

MORNING = datetime(2026, 12, 22, 7, 0, 5, tzinfo=timezone.utc)
NOON = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
TOMORROW = datetime(2026, 12, 23, 7, 0, tzinfo=timezone.utc)


@pytest.fixture
def conn():
    c = quota.connect()
    yield c
    c.close()


def test_quota_allows_one_manual_update_after_the_morning_run(conn):
    quota.record(conn, "Example Bank", "ingest", MORNING)
    assert quota.next_manual(conn, "example-bank", NOON, TOMORROW) is None


def test_quota_refuses_the_second_and_says_when(conn):
    quota.record(conn, "example-bank", "ingest", MORNING)
    quota.record(conn, "example-bank", "manual", NOON)
    later = NOON + timedelta(hours=2)
    when = quota.next_manual(conn, "example-bank", later, TOMORROW)
    assert when == TOMORROW                      # after the next scheduled run
    # and it is true: once that run is recorded, an update is allowed
    quota.record(conn, "example-bank", "ingest", TOMORROW + timedelta(seconds=5))
    assert quota.next_manual(conn, "example-bank", TOMORROW + timedelta(minutes=5),
                             TOMORROW + timedelta(days=1)) is None


def test_quota_with_no_schedule(conn):
    quota.record(conn, "example-bank", "manual", MORNING)
    quota.record(conn, "example-bank", "retry", MORNING + timedelta(minutes=1))
    assert quota.next_manual(conn, "example-bank", NOON, None) is None
    quota.record(conn, "example-bank", "manual", NOON)
    when = quota.next_manual(conn, "example-bank", NOON + timedelta(hours=1), None)
    assert when == MORNING + quota.WINDOW
    assert quota.next_manual(conn, "example-bank", when - timedelta(seconds=1), None) == when
    assert quota.next_manual(conn, "example-bank", when, None) is None


def test_the_morning_run_does_not_count_the_run_of_the_day_before(conn):
    """The daily run starts a few seconds after the hour: a 24 h window would count two."""
    quota.record(conn, "example-bank", "ingest", MORNING - timedelta(days=1) + timedelta(seconds=9))
    quota.record(conn, "example-bank", "ingest", MORNING)
    assert quota.next_manual(conn, "example-bank", MORNING + timedelta(minutes=1), TOMORROW) is None


def test_a_full_window_waits_for_room_even_after_the_scheduled_run(conn):
    for minutes in (0, 30, 60, 90):
        quota.record(conn, "example-bank", "manual", NOON + timedelta(minutes=minutes))
    when = quota.next_manual(conn, "example-bank", NOON + timedelta(hours=2), TOMORROW)
    # the scheduled run counts too: only one of the four may still be in the window
    assert when == NOON + timedelta(minutes=60) + quota.WINDOW


def test_an_overdue_run_still_keeps_its_room(conn):
    quota.record(conn, "example-bank", "manual", NOON)
    now = TOMORROW + timedelta(minutes=2)
    when = quota.next_manual(conn, "example-bank", now, TOMORROW)
    assert when is not None and when > now


def test_banks_are_counted_apart(conn):
    for _ in range(4):
        quota.record(conn, "example-bank", "manual", NOON)
    assert quota.next_manual(conn, "other-bank", NOON, TOMORROW) is None


def test_another_time_zone_is_the_same_moment(conn):
    quota.record(conn, "example-bank", "ingest", MORNING)
    quota.record(conn, "example-bank", "manual", NOON.astimezone(timezone(timedelta(hours=-9))))
    assert quota.next_manual(conn, "example-bank", NOON + timedelta(hours=1), TOMORROW) == TOMORROW


def test_a_record_that_cannot_be_written_raises():
    empty = sqlite3.connect(":memory:")          # migration 016 not applied
    with pytest.raises(quota.NotRecorded):
        quota.record(empty, "example-bank", "manual", NOON)


def test_the_record_is_committed_before_the_call(conn):
    quota.record(conn, "example-bank", "manual", NOON)
    other = quota.connect()
    assert other.execute("SELECT COUNT(*) FROM bank_accesses").fetchone()[0] == 1
    other.close()
