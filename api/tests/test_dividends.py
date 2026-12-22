"""Test di get_dividends (dividendi e reddito passivo) su SQLite in-memory.

Contratto: {"range", "months":[{month, gross, tax, net}], "cumulato_net",
"by_symbol":[{symbol, net}], "fx_note"} — tutto su amount_base (EUR).
Convenzione segni (fedele al dato): gross >= 0, tax <= 0 (le ritenute sono
importi negativi nel Flex), net = gross + tax.

Seed con date FISSE nel passato per mesi/simboli (il filtro range usa
clock.today(): i casi di finestra usano MAX/YTD in modo robusto).

Perimetro: SOLO source='ibkr' con category DIVIDEND/DIVIDEND_TAX. I depositi
IBKR e i movimenti bancari EB non c'entrano. La card è informativa: i dividendi
IBKR sono GIÀ dentro il NAV, quindi get_summary NON deve cambiare.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core import clock
from api.main import app, _get_db_connection
from api.queries import get_dividends

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)

_ANNO = clock.today().year


def _seed(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO accounts (source, name, type, institution) "
        "VALUES ('ibkr', 'U1', 'broker', 'Interactive Brokers')"
    )
    ibkr_id = cur.lastrowid
    cur.execute(
        "INSERT INTO accounts (source, name, type, institution) "
        "VALUES ('enablebanking', 'revolut-1', 'bank', 'Revolut')"
    )
    eb_id = cur.lastrowid

    rows = [
        # (account, date, amount, ccy, amount_base, counterparty, category, raw_ref)
        # nov anno-1: ACME 5.00 USD -> 4.00 EUR, ritenuta -0.75 -> -0.60 (cambio 0.8)
        (ibkr_id, f"{_ANNO - 1}-11-05", 5.0, "USD", 4.0, "ACME", "DIVIDEND", "ibkr:d1"),
        (ibkr_id, f"{_ANNO - 1}-11-05", -0.75, "USD", -0.6, "ACME", "DIVIDEND_TAX", "ibkr:t1"),
        # mar anno corrente: FOOBAR 10.00 -> 9.00, ritenuta -1.50 -> -1.35 (cambio 0.9)
        (ibkr_id, f"{_ANNO}-03-18", 10.0, "USD", 9.0, "FOOBAR", "DIVIDEND", "ibkr:d2"),
        (ibkr_id, f"{_ANNO}-03-18", -1.5, "USD", -1.35, "FOOBAR", "DIVIDEND_TAX", "ibkr:t2"),
        # apr anno corrente: EXMPL 0.50 -> 0.45 (senza ritenuta)
        (ibkr_id, f"{_ANNO}-04-15", 0.5, "USD", 0.45, "EXMPL", "DIVIDEND", "ibkr:d3"),
        # rumore che NON deve entrare: deposito IBKR + movimento bancario EB
        (ibkr_id, f"{_ANNO}-03-05", 1000.0, "EUR", 1000.0, "IBKR", "deposit", "ibkr:dep1"),
        (eb_id, f"{_ANNO}-03-06", -25.0, "EUR", -25.0, "Esselunga", "CARD_PAYMENT", "eb:1"),
    ]
    cur.executemany(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "counterparty, category, is_recurring, raw_ref) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
        rows,
    )
    conn.commit()


@pytest.fixture()
def conn():
    # check_same_thread=False: il TestClient esegue le route in un altro thread
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    _seed(c)
    yield c
    c.close()


# --- Aggregazione mensile -------------------------------------------------------

def test_months_gross_tax_net_max(conn):
    out = get_dividends(conn, "MAX")
    assert out["range"] == "MAX"
    months = {m["month"]: m for m in out["months"]}
    assert set(months) == {f"{_ANNO - 1}-11", f"{_ANNO}-03", f"{_ANNO}-04"}

    nov = months[f"{_ANNO - 1}-11"]
    assert nov["gross"] == pytest.approx(4.0)
    assert nov["tax"] == pytest.approx(-0.6)   # negativa, com'è nel dato
    assert nov["net"] == pytest.approx(3.4)

    mar = months[f"{_ANNO}-03"]
    assert mar["gross"] == pytest.approx(9.0)  # il deposito 1000 NON entra
    assert mar["net"] == pytest.approx(9.0 - 1.35)

    apr = months[f"{_ANNO}-04"]
    assert apr["tax"] == 0.0                        # nessuna ritenuta quel mese
    assert apr["net"] == pytest.approx(0.45)

    # mesi ordinati crescenti
    assert [m["month"] for m in out["months"]] == sorted(m["month"] for m in out["months"])


def test_cumulato_net_is_sum_of_months(conn):
    out = get_dividends(conn, "MAX")
    atteso = sum(m["net"] for m in out["months"])
    assert out["cumulato_net"] == pytest.approx(atteso)
    assert out["cumulato_net"] == pytest.approx(
        4.0 - 0.6 + 9.0 - 1.35 + 0.45
    )


def test_by_symbol_net_sorted_desc(conn):
    out = get_dividends(conn, "MAX")
    simboli = {r["symbol"]: r["net"] for r in out["by_symbol"]}
    assert simboli["ACME"] == pytest.approx(3.4)
    assert simboli["FOOBAR"] == pytest.approx(7.65)
    assert simboli["EXMPL"] == pytest.approx(0.45)
    # ordinati per net decrescente
    nets = [r["net"] for r in out["by_symbol"]]
    assert nets == sorted(nets, reverse=True)


def test_range_ytd_excludes_previous_year(conn):
    out = get_dividends(conn, "YTD")
    months = [m["month"] for m in out["months"]]
    assert f"{_ANNO - 1}-11" not in months
    assert f"{_ANNO}-03" in months
    # cumulato coerente con la finestra (solo anno corrente)
    assert out["cumulato_net"] == pytest.approx(9.0 - 1.35 + 0.45)


def test_fx_note_null_when_all_converted(conn):
    assert get_dividends(conn, "MAX")["fx_note"] is None


def test_fx_note_when_amount_base_missing(conn):
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "counterparty, category, is_recurring, raw_ref) "
        "VALUES (1, ?, 1.0, 'USD', NULL, 'ZZZ', 'DIVIDEND', 0, 'ibkr:dx')",
        (f"{_ANNO}-04-02",),
    )
    conn.commit()
    out = get_dividends(conn, "MAX")
    assert out["fx_note"] is not None  # onestà: riga esclusa, nota presente


def test_invalid_range_raises(conn):
    with pytest.raises(ValueError):
        get_dividends(conn, "3M")


def test_no_dividends_empty_state(conn):
    conn.execute("DELETE FROM transactions WHERE category IN ('DIVIDEND','DIVIDEND_TAX')")
    conn.commit()
    out = get_dividends(conn, "MAX")
    assert out["months"] == []
    assert out["by_symbol"] == []
    assert out["cumulato_net"] == 0.0


# --- Endpoint HTTP ---------------------------------------------------------------

def test_endpoint_dividends(conn):
    app.dependency_overrides[_get_db_connection] = lambda: conn
    try:
        client = TestClient(app)
        r = client.get("/api/dividends?range=MAX")
        assert r.status_code == 200
        body = r.json()
        assert body["range"] == "MAX"
        assert {"months", "cumulato_net", "by_symbol", "fx_note"} <= set(body)
        # range invalido -> 422 (validazione FastAPI sul Literal)
        assert client.get("/api/dividends?range=XX").status_code == 422
    finally:
        app.dependency_overrides.clear()
