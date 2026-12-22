"""Incident state machine: hysteresis, notification bookkeeping, retry of failed deliveries."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.providers import Incident
from monitor import incidents
from monitor.tests.conftest import NOW


def _inc(key="ingest:ibkr", title="IBKR could not be updated", detail="[1012] Token has expired",
         fix="Fix it", alert_type="source_broken") -> Incident:
    return Incident(key, title, detail, fix, alert_type)


def _cycle(db, present, step: int, **kw):
    """One monitor cycle `step` quarter hours after NOW; commits like the cycle does."""
    transition = incidents.update_incidents(db, present, NOW + timedelta(minutes=15 * step), **kw)
    db.commit()
    return transition


def _rows(db):
    return db.execute("SELECT key, closed_at, notified_open_at, notified_close_at, misses "
                      "FROM incidents ORDER BY id").fetchall()


def test_new_incident_opens(db):
    transition = _cycle(db, [_inc()], 0)
    assert [i.key for i in transition.opened] == ["ingest:ibkr"] and transition.closed == []
    assert transition.opened_at["ingest:ibkr"] == NOW
    [(key, closed, notified_open, notified_close, misses)] = _rows(db)
    assert key == "ingest:ibkr" and closed is None and misses == 0
    assert notified_open is None and notified_close is None  # update_incidents never marks


def test_persistent_incident_notifies_once(db):
    first = _cycle(db, [_inc()], 0)
    assert len(first.opened) == 1
    assert [i.key for i in incidents.pending_notifications(db).opened] == ["ingest:ibkr"]
    incidents.mark_notified(db, ["ingest:ibkr"], [], NOW)
    for step in (1, 2, 3):
        again = _cycle(db, [_inc(detail="[1012] Token has expired (still)")], step)
        assert again.opened == [] and again.closed == []
        pending = incidents.pending_notifications(db)
        assert pending.opened == [] and pending.closed == []
    assert len(_rows(db)) == 1


def test_pending_lists_unnotified_open_incidents_until_marked(db):
    _cycle(db, [_inc()], 0)
    _cycle(db, [_inc()], 1)
    assert len(incidents.pending_notifications(db).opened) == 1  # delivery failed: still pending
    pending = incidents.pending_notifications(db)
    assert pending.opened[0].detail == "[1012] Token has expired"
    assert pending.opened_at["ingest:ibkr"] == NOW
    incidents.mark_notified(db, ["ingest:ibkr"], [], NOW)
    assert incidents.pending_notifications(db).opened == []


def test_present_incident_is_refreshed(db):
    _cycle(db, [_inc(detail="old detail")], 0)
    _cycle(db, [_inc(detail="new detail", title="New title", fix="New fix")], 1)
    [row] = incidents.pending_notifications(db).opened
    assert (row.title, row.detail, row.fix_steps) == ("New title", "new detail", "New fix")


def test_one_clean_cycle_does_not_close(db):
    """Flapping: present, absent once, present -> no closed/re-open pair."""
    _cycle(db, [_inc()], 0)
    incidents.mark_notified(db, ["ingest:ibkr"], [], NOW)
    assert _cycle(db, [], 1).closed == []
    assert _rows(db)[0][4] == 1  # one miss
    back = _cycle(db, [_inc()], 2)
    assert back.opened == [] and back.closed == []
    rows = _rows(db)
    assert len(rows) == 1 and rows[0][1] is None and rows[0][4] == 0
    assert incidents.pending_notifications(db).opened == []


def test_closes_after_two_clean_cycles(db):
    _cycle(db, [_inc(alert_type="consent_expiring")], 0)
    incidents.mark_notified(db, ["ingest:ibkr"], [], NOW)
    assert _cycle(db, [], 1).closed == []
    closed = _cycle(db, [], 2).closed
    [row] = closed
    assert set(row) == {"id", "key", "title", "alert_type", "opened_at", "closed_at"}
    assert row["key"] == "ingest:ibkr" and row["alert_type"] == "consent_expiring"
    assert row["opened_at"] == NOW and row["closed_at"] == NOW + timedelta(minutes=30)
    assert [c["id"] for c in incidents.pending_notifications(db).closed] == [row["id"]]
    incidents.mark_notified(db, [], [row["id"]], NOW)
    assert incidents.pending_notifications(db).closed == []
    assert _cycle(db, [], 3).closed == []  # nothing left to close


def test_misses_to_close_is_a_parameter(db):
    _cycle(db, [_inc()], 0)
    assert len(_cycle(db, [], 1, misses_to_close=1).closed) == 1


def test_reopen_creates_new_row(db):
    _cycle(db, [_inc()], 0)
    _cycle(db, [], 1)
    _cycle(db, [], 2)
    reopened = _cycle(db, [_inc()], 3)
    assert [i.key for i in reopened.opened] == ["ingest:ibkr"]
    rows = _rows(db)
    assert len(rows) == 2 and rows[0][1] is not None and rows[1][1] is None


def test_pending_survives_failed_delivery_of_the_recovery(db):
    _cycle(db, [_inc()], 0)
    incidents.mark_notified(db, ["ingest:ibkr"], [], NOW)
    _cycle(db, [], 1)
    _cycle(db, [], 2)
    for step in (3, 4, 5):  # the channel is down: nothing marked
        _cycle(db, [], step)
        assert len(incidents.pending_notifications(db).closed) == 1


def test_incident_closed_before_it_was_ever_announced_stays_silent(db):
    _cycle(db, [_inc()], 0)  # the open alert was never delivered
    _cycle(db, [], 1)
    _cycle(db, [], 2)
    pending = incidents.pending_notifications(db)
    assert pending.opened == [] and pending.closed == []


def test_mark_notified_touches_only_the_listed_incidents(db):
    _cycle(db, [_inc("a:1"), _inc("b:2")], 0)
    incidents.mark_notified(db, ["a:1"], [], NOW)
    assert [i.key for i in incidents.pending_notifications(db).opened] == ["b:2"]


def test_duplicate_keys_in_one_cycle_open_one_incident(db):
    transition = _cycle(db, [_inc(), _inc(detail="second")], 0)
    assert len(transition.opened) == 1 and len(_rows(db)) == 1


def test_update_does_not_commit_so_a_dry_run_can_roll_back(db):
    incidents.update_incidents(db, [_inc()], NOW)
    db.rollback()
    assert _rows(db) == []


def test_incidents_of_a_crashed_provider_are_carried_over(db):
    consent = _inc("consent:enablebanking:Invented Bank", "Consent")
    other = _inc("consent:ibkr:Other", "Other")
    ingest = _inc("ingest:enablebanking", "Core check of the same provider")
    _cycle(db, [consent, other, ingest], 0)
    _cycle(db, [], 1, frozen_providers=("enablebanking",))  # ibkr's and the core incident miss once
    assert dict((r[0], r[4]) for r in _rows(db)) == {
        "consent:enablebanking:Invented Bank": 0, "consent:ibkr:Other": 1, "ingest:enablebanking": 1}
    for step in range(2, 6):
        transition = _cycle(db, [], step, frozen_providers=("enablebanking",))
    rows = {r[0]: r for r in _rows(db)}
    assert rows["consent:enablebanking:Invented Bank"][1] is None  # still open, never closed
    assert rows["consent:ibkr:Other"][1] is not None  # another provider: closes as usual
    assert rows["ingest:enablebanking"][1] is not None  # `<prefix>:<provider>` is the core checks' key
    assert transition.closed == [] and transition.opened == []


def test_carried_over_incident_misses_start_again_when_the_provider_recovers(db):
    _cycle(db, [_inc("consent:enablebanking:Bank", "Consent")], 0)
    _cycle(db, [], 1)                                                  # one miss
    _cycle(db, [], 2, frozen_providers=("enablebanking",))             # carried: counts as present
    assert _cycle(db, [], 3).closed == []                              # a miss again, not a close
    assert len(_cycle(db, [], 4).closed) == 1
