"""An install with only banks, or with nothing yet: every answer says what is missing, in the
language in use, and never pretends that the API is broken."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from api.main import _get_db_connection, app
from api.tests.test_cassa import OGGI, build_conn, freeze_today


@pytest.fixture()
def bank_only():
    c = build_conn()
    for table in ("net_worth_snapshots", "positions", "trades"):
        c.execute(f"DELETE FROM {table}")
    c.execute("DELETE FROM transactions WHERE account_id IN (SELECT id FROM accounts WHERE source = 'ibkr')")
    c.execute("DELETE FROM accounts WHERE source = 'ibkr'")
    return c


@pytest.fixture()
def nothing(bank_only):
    for table in ("transactions", "balances", "accounts"):
        bank_only.execute(f"DELETE FROM {table}")
    return bank_only


def _client(conn, monkeypatch, lang="en"):
    monkeypatch.setenv("APP_LANGUAGE", lang)
    freeze_today(monkeypatch, OGGI)
    app.dependency_overrides[_get_db_connection] = lambda: conn
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clean():
    yield
    app.dependency_overrides.clear()


def test_ready_with_only_banks(bank_only, monkeypatch):
    c = _client(bank_only, monkeypatch)
    assert c.get("/api/ready").json() == {"bank": True, "spending": True, "nav_days": 0}
    assert c.get("/api/cassa").json()["has_accounts"] is True
    assert c.get("/api/spese").json()["has_accounts"] is True


def test_ready_with_nothing(nothing, monkeypatch):
    c = _client(nothing, monkeypatch)
    assert c.get("/api/ready").json() == {"bank": False, "spending": False, "nav_days": 0}
    for path in ("/api/cassa", "/api/spese"):
        r = c.get(path)
        assert r.status_code == 200 and r.json()["has_accounts"] is False
    for path in ("/api/timeseries", "/api/allocation", "/api/benchmark", "/api/dividends", "/api/costi", "/api/realized"):
        assert c.get(path).status_code == 200, path


def test_a_bank_connected_this_month_has_no_full_month_of_spending(bank_only, monkeypatch):
    bank_only.execute("DELETE FROM transactions WHERE date < ?", (OGGI.replace(day=1).isoformat(),))
    c = _client(bank_only, monkeypatch)
    assert c.get("/api/ready").json() == {"bank": True, "spending": False, "nav_days": 0}
    assert c.get("/api/fire").status_code == 422
    assert c.get("/api/fire?spese_annue=20000").status_code == 200    # typed by hand: it works


def test_one_snapshot_is_counted(bank_only, monkeypatch):
    bank_only.execute("INSERT INTO accounts (id, source, name, currency) VALUES (900, 'ibkr', 'x', 'EUR')")
    bank_only.execute("INSERT INTO net_worth_snapshots (snapshot_date, total_assets, net_worth) VALUES (?, 100.0, 100.0)",
                      ((OGGI - timedelta(days=1)).isoformat(),))
    assert _client(bank_only, monkeypatch).get("/api/ready").json()["nav_days"] == 1


ERRORS = [
    ("/api/summary", 422, "at least two days", "almeno due giorni"),
    ("/api/montecarlo", 422, "at least two days", "almeno due giorni"),
    ("/api/fire", 422, "spending", "spese"),
    ("/api/cassa?month=2026-13", 400, "Not a valid month", "Mese non valido"),
    ("/api/summary?ccy=XYZ", 400, "Currency not allowed", "Valuta non ammessa"),
]


@pytest.mark.parametrize("path, status, en, it", ERRORS)
def test_the_details_of_the_errors_follow_the_language(nothing, monkeypatch, path, status, en, it):
    for lang, wanted, other in (("en", en, it), ("it", it, en)):
        r = _client(nothing, monkeypatch, lang).get(path)
        assert r.status_code == status
        assert wanted in r.json()["detail"] and other not in r.json()["detail"], r.json()


def test_an_unforeseen_calculation_error_has_a_text_too(bank_only, monkeypatch, caplog):
    import api.main as main

    def broken(*a, **k):
        raise ValueError("indice vuoto")

    monkeypatch.setattr(main, "get_summary", broken)
    r = _client(bank_only, monkeypatch).get("/api/summary")
    assert r.status_code == 422 and "cannot be calculated" in r.json()["detail"]
    assert "indice vuoto" in caplog.text        # the cause stays in the log


def test_a_rule_without_a_counterparty_is_refused_in_the_language(bank_only, monkeypatch):
    tx = bank_only.execute("SELECT t.id FROM transactions t JOIN accounts a ON a.id = t.account_id "
                           "WHERE a.source = 'enablebanking' LIMIT 1").fetchone()[0]
    bank_only.execute("UPDATE transactions SET counterparty = NULL WHERE id = ?", (tx,))
    r = _client(bank_only, monkeypatch).post(
        f"/api/movimenti/{tx}/categoria", json={"categoria": "Viaggi", "crea_regola": True})
    assert r.status_code == 400 and "no counterparty" in r.json()["detail"]
