"""Enable Banking descriptor: consent diagnosis, consent expiry and per-institution account
freshness. Every bank name and account value is invented."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core import i18n, providers
from core.providers import CheckContext
from connectors.enablebanking.provider import PROVIDER

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
SCHEMA = (Path(__file__).resolve().parents[3] / "monitor" / "tests" / "schema_checks_sqlite.sql")


@pytest.fixture
def session_file(tmp_path, monkeypatch):
    path = tmp_path / "session.json"
    monkeypatch.setenv("ENABLEBANKING_SESSION_FILE", str(path))
    monkeypatch.setenv("APP_TIMEZONE", "UTC")

    def write(banks: dict[str, int | None]) -> Path:
        state = {"account_uids": ["uid-secret-1"], "session_id": "sess-secret",
                 "banche": {name: {"paese": "IT", "account_uids": ["uid-secret-1"],
                                   "valid_until": None if days is None else
                                   (NOW + timedelta(days=days)).isoformat().replace("+00:00", "Z")}
                            for name, days in banks.items()}}
        path.write_text(json.dumps(state), encoding="utf-8")
        return path

    return write


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    yield conn
    conn.close()


def _ctx(db, lang="en") -> CheckContext:
    return CheckContext(conn=db, now=NOW, lang=lang)


def _account(db, institution, days_ago, name):
    fetched = None if days_ago is None else (NOW.date() - timedelta(days=days_ago)).isoformat()
    db.execute("INSERT INTO accounts (source, name, institution, ultimo_fetch) VALUES "
               "('enablebanking', ?, ?, ?)", (name, institution, fetched))


# ------------------------------------------------------------------ diagnose

@pytest.mark.parametrize("error", ["HTTP 401 Unauthorized", "status 403 forbidden",
                                   "PROVIDER_PARTIAL skipped=1 total=3 reasons=HTTP 403 x1"])
def test_401_and_403_map_to_the_consent_fix(error):
    fix = PROVIDER.diagnose(error)
    assert fix.steps_key == "enablebanking.fix.consent.steps"


@pytest.mark.parametrize("lang", ["en", "it"])
def test_consent_fix_uses_the_cli_service(lang):
    steps = i18n.t("enablebanking.fix.consent.steps", lang, rerun_command="RERUN")
    assert "docker compose run --rm cli enablebanking consenso rinnova" in steps
    assert "docker compose run --rm cli enablebanking consenso completa" in steps


@pytest.mark.parametrize("error", ["HTTP 429", "HTTP 400 x1", "timeout after 4010 ms", ""])
def test_other_errors_have_no_fix(error):
    assert PROVIDER.diagnose(error) is None


# ------------------------------------------------------------------- consents

def test_consent_within_7_days_and_expired(db, session_file):
    session_file({"Invented Bank A": 7, "Invented Bank B": -2, "Invented Bank C": 30,
                  "Invented Bank D": None})
    found = {i.key: i for i in PROVIDER.extra_checks(_ctx(db))}
    assert set(found) == {"consent:enablebanking:Invented Bank A", "consent:enablebanking:Invented Bank B"}
    assert all(i.alert_type == "consent_expiring" for i in found.values())
    assert "expired" in found["consent:enablebanking:Invented Bank B"].title.lower()
    assert "Invented Bank A" in found["consent:enablebanking:Invented Bank A"].fix_steps
    blob = json.dumps([[i.title, i.detail, i.fix_steps] for i in found.values()])
    assert "uid-secret-1" not in blob and "sess-secret" not in blob


def test_consent_8_days_ok(db, session_file):
    session_file({"Invented Bank A": 8})
    assert PROVIDER.extra_checks(_ctx(db)) == []


def test_consent_window_follows_the_setting(db, session_file, monkeypatch):
    session_file({"Invented Bank A": 12})
    monkeypatch.setenv("CONSENT_WARNING_DAYS", "14")
    assert [i.key for i in PROVIDER.extra_checks(_ctx(db))] == ["consent:enablebanking:Invented Bank A"]


def test_missing_session_file_means_no_consents(db, tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLEBANKING_SESSION_FILE", str(tmp_path / "absent.json"))
    assert PROVIDER.extra_checks(_ctx(db)) == []


def test_unreadable_session_file_fails_the_check_instead_of_reporting_no_consents(
        db, tmp_path, monkeypatch):
    """"No consents" would close the open consent incidents as recovered; a failing check makes
    the monitor keep them open (the provider's incidents are carried over)."""
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("ENABLEBANKING_SESSION_FILE", str(broken))
    with pytest.raises(ValueError):
        PROVIDER.extra_checks(_ctx(db))


def test_every_incident_key_names_the_provider(db, session_file):
    session_file({"Invented Bank A": 3, "Invented Bank B": -2})
    _account(db, "Invented Bank A", 5, "acct-hash-aaaa1111")
    _account(db, None, 5, "acct-hash-zzzz1111")
    found = PROVIDER.extra_checks(_ctx(db))
    assert len(found) == 4
    assert all(providers.owns_key("enablebanking", i.key) for i in found), [i.key for i in found]


# ------------------------------------------------------ per-account freshness

def test_stale_accounts_grouped_per_institution_with_a_count(db, tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLEBANKING_SESSION_FILE", str(tmp_path / "absent.json"))
    _account(db, "Invented Bank A", 3, "acct-hash-aaaa1111")   # stale
    _account(db, "Invented Bank A", 5, "acct-hash-aaaa2222")   # stale
    _account(db, "Invented Bank A", 1, "acct-hash-aaaa3333")   # fresh
    _account(db, "Invented Bank B", 2, "acct-hash-bbbb1111")   # exactly the limit: fresh
    _account(db, "Invented Bank C", None, "acct-hash-cccc1111")  # never fetched: unknown, skipped
    found = PROVIDER.extra_checks(_ctx(db))
    assert [i.key for i in found] == ["stale:enablebanking:Invented Bank A"]
    incident = found[0]
    assert incident.alert_type == "source_broken"
    assert "Invented Bank A" in incident.title and "2" in incident.title
    assert "5 days" in incident.detail and "2 days" in incident.detail
    blob = json.dumps([incident.title, incident.detail, incident.fix_steps])
    assert "acct-hash" not in blob


def test_stale_account_threshold_is_a_setting(db, tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLEBANKING_SESSION_FILE", str(tmp_path / "absent.json"))
    _account(db, "Invented Bank A", 3, "acct-hash-aaaa1111")
    monkeypatch.setenv("PROVIDER_ENABLEBANKING_ACCOUNT_STALE_DAYS", "3")
    assert PROVIDER.extra_checks(_ctx(db)) == []
    monkeypatch.setenv("PROVIDER_ENABLEBANKING_ACCOUNT_STALE_DAYS", "2")
    assert len(PROVIDER.extra_checks(_ctx(db))) == 1


def test_stale_account_default_is_two_days():
    assert next(s for s in PROVIDER.settings
                if s.key == "PROVIDER_ENABLEBANKING_ACCOUNT_STALE_DAYS").default == "2"


def test_account_check_tolerates_missing_tables(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLEBANKING_SESSION_FILE", str(tmp_path / "absent.json"))
    empty = CheckContext(conn=sqlite3.connect(":memory:"), now=NOW, lang="en")
    assert PROVIDER.extra_checks(empty) == []


def test_stale_account_incident_in_italian(db, tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLEBANKING_SESSION_FILE", str(tmp_path / "absent.json"))
    _account(db, "Invented Bank A", 4, "acct-hash-aaaa1111")
    en = PROVIDER.extra_checks(_ctx(db, "en"))[0]
    it = PROVIDER.extra_checks(_ctx(db, "it"))[0]
    assert it.title != en.title and it.fix_steps != en.fix_steps


def test_provider_is_registered_with_its_settings():
    assert providers.get_provider("enablebanking") is PROVIDER


def test_switched_off_uses_the_slugs_of_the_session_file(db, session_file, monkeypatch):
    session_file({"Invented Bank": 3, "Invented-Bank": 3})
    _account(db, "Invented Bank", 5, "acct-hash-aaaa1111")
    _account(db, "Invented-Bank", 5, "acct-hash-bbbb1111")
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "invented-bank-2")
    assert [i.key for i in PROVIDER.extra_checks(_ctx(db))] == [
        "consent:enablebanking:Invented Bank", "stale:enablebanking:Invented Bank"]


def test_switched_off_in_another_spelling(db, session_file, monkeypatch):
    session_file({"Buddybank": 3})
    _account(db, "Buddy Bank", 5, "acct-hash-aaaa1111")
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "buddybank")
    assert PROVIDER.extra_checks(_ctx(db)) == []


def test_a_bank_switched_off_raises_no_alert(db, session_file, monkeypatch):
    session_file({"Invented Bank A": 3, "Invented Bank B": 3})
    _account(db, "Invented Bank A", 5, "acct-hash-aaaa1111")
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "invented-bank-a")
    assert [i.key for i in PROVIDER.extra_checks(_ctx(db))] == ["consent:enablebanking:Invented Bank B"]
