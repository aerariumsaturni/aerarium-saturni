"""Alert messages: grouped per alert type, translated, one initial-state message on first run."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from core.notify import Message
from core.providers import Incident
from monitor import incidents, messages
from monitor.incidents import Transition

OPENED = datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)
CLOSED = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)


def _inc(key, title, alert_type="source_broken", detail="the detail", fix="Fix title\n1. do it") -> Incident:
    return Incident(key, title, detail, fix, alert_type)


def _pending(*opened: Incident, closed=()) -> Transition:
    return Transition(opened=list(opened), closed=list(closed),
                      opened_at={i.key: OPENED for i in opened})


def _closed(id_, key, title, alert_type="source_broken") -> dict:
    return {"id": id_, "key": key, "title": title, "alert_type": alert_type,
            "opened_at": OPENED, "closed_at": CLOSED}


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    monkeypatch.setenv("APP_LANGUAGE", "en")
    monkeypatch.delenv("APP_BASE_URL", raising=False)


def test_one_incident_message_has_title_since_detail_and_steps():
    [msg] = messages.build_messages(_pending(_inc("ingest:ibkr", "IBKR could not be updated")), False, "en")
    assert isinstance(msg, Message) and msg.type == "source_broken"
    assert msg.title == "IBKR could not be updated"
    for part in ("IBKR could not be updated", "Since Dec 17, 2026", "the detail",
                 "How to fix:", "Fix title", "1. do it"):
        assert part in msg.text, part
    assert msg.html is None and msg.url is None


def test_messages_grouped_per_type(monkeypatch):
    monkeypatch.setenv("APP_BASE_URL", "https://dash.example.test")
    pending = _pending(
        _inc("ingest:ibkr", "IBKR could not be updated"),
        _inc("stale:ecb", "ECB: no new data"),
        _inc("consent:Invented Bank", "Invented Bank: consent expires", "consent_expiring"),
        _inc("upload-rejected:alpiancsv", "Alpian: upload rejected", "manual_upload_rejected"),
        closed=[_closed(7, "disk:full", "The disk is almost full")])
    msgs = messages.build_messages(pending, False, "en")
    assert [m.type for m in msgs] == ["source_broken", "consent_expiring", "manual_upload_rejected",
                                      "source_recovered"]
    broken, consent, upload, recovered = msgs
    assert broken.title == "2 things need fixing"
    assert "IBKR could not be updated" in broken.text and "ECB: no new data" in broken.text
    assert consent.title == "Invented Bank: consent expires" and upload.title == "Alpian: upload rejected"
    assert recovered.title == "Fixed: The disk is almost full"
    assert "Open from Dec 17, 2026 to Dec 21, 2026" in recovered.text
    assert all(m.url == "https://dash.example.test" for m in msgs)


def test_several_recovered_are_one_message():
    pending = _pending(closed=[_closed(1, "a:1", "A"), _closed(2, "b:2", "B")])
    [msg] = messages.build_messages(pending, False, "en")
    assert msg.type == "source_recovered" and msg.title == "2 things are fixed"
    assert "A" in msg.text and "B" in msg.text


def test_first_run_initial_state():
    pending = _pending(_inc("ingest:ibkr", "IBKR could not be updated"),
                       _inc("consent:Invented Bank", "Invented Bank: consent expires", "consent_expiring"),
                       _inc("disk:full", "The disk is almost full"))
    [msg] = messages.build_messages(pending, True, "en")
    assert msg.type == "source_broken" and msg.title == "Initial check: 3 things need fixing"
    for title in ("IBKR could not be updated", "Invented Bank: consent expires", "The disk is almost full"):
        assert title in msg.text


def test_first_run_with_nothing_wrong_sends_nothing():
    assert messages.build_messages(_pending(), True, "en") == []


def test_no_messages_when_nothing_pending():
    assert messages.build_messages(_pending(), False, "en") == []


def test_messages_it_and_en():
    pending = _pending(_inc("a:1", "First"), _inc("b:2", "Second"), closed=[_closed(3, "c:3", "Third")])
    en = messages.build_messages(pending, False, "en")
    it = messages.build_messages(pending, False, "it")
    assert [m.type for m in en] == [m.type for m in it]
    assert en[0].title == "2 things need fixing" and it[0].title == "2 cose da sistemare"
    assert "Come sistemare:" in it[0].text and "How to fix:" in en[0].text
    assert "Dal 17/12/2026" in it[0].text
    assert it[1].title == "Risolto: Third"
    first_run = messages.build_messages(pending, True, "it")
    assert first_run[0].title == "Controllo iniziale: 2 cose da sistemare"


def test_alerts_say_which_incidents_each_message_covers():
    pending = _pending(_inc("ingest:ibkr", "IBKR"), _inc("consent:Bank", "Bank", "consent_expiring"),
                       closed=[_closed(4, "disk:full", "Disk"), _closed(5, "backup:stale", "Backup")])
    alerts = messages.build_alerts(pending, False, "en")
    assert [a.message.type for a in alerts] == ["source_broken", "consent_expiring", "source_recovered"]
    assert [a.opened_keys for a in alerts] == [["ingest:ibkr"], ["consent:Bank"], []]
    assert [a.closed_ids for a in alerts] == [[], [], [4, 5]]
    first = messages.build_alerts(pending, True, "en")
    assert first[0].opened_keys == ["ingest:ibkr", "consent:Bank"]
    assert [a.message.type for a in first] == ["source_broken", "source_recovered"]


def test_unknown_alert_type_is_sent_as_source_broken_and_warned_once(caplog):
    """`notify` raises for an unregistered type, so the alert would be retried forever."""
    messages._warned_types.clear()
    pending = _pending(_inc("x:1", "Custom", "custom_type"), _inc("ingest:ibkr", "IBKR"))
    with caplog.at_level("WARNING", logger="monitor.messages"):
        [alert] = messages.build_alerts(pending, False, "en")
        messages.build_alerts(pending, False, "en")
    assert alert.message.type == "source_broken"
    assert alert.opened_keys == ["x:1", "ingest:ibkr"]
    assert caplog.text.count("custom_type") == 1


def test_messages_from_the_database_round_trip(db, now):
    incidents.update_incidents(db, [_inc("ingest:ibkr", "IBKR could not be updated")], now)
    db.commit()
    [msg] = messages.build_messages(incidents.pending_notifications(db), False, "en")
    assert "Since Dec 21, 2026" in msg.text
