"""Smoke test delle route FastAPI con connessione SQLite iniettata.

Usa lo stesso seed di test_queries.py. L'iniezione avviene tramite
app.dependency_overrides: la dependency _get_db_connection viene sostituita
con un generatore che restituisce una connessione sqlite in-memory seedata.

Non si apre nessuna porta di rete: TestClient usa il transport ASGI diretto.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app, _get_db_connection

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)

# ---------------------------------------------------------------------------
# Fixture: DB seedato (stessa logica di test_queries.py)
# ---------------------------------------------------------------------------


def _build_seeded_conn() -> sqlite3.Connection:
    """Crea e restituisce una connessione sqlite in-memory seedata."""
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))

    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES ('ibkr', 'Test Account', 'broker', 'EUR', 'IBKR')"
    )
    acc_id = c.execute("SELECT last_insert_rowid()").fetchone()[0]

    snapshots = [
        ("2026-01-01", 10000.00, 10000.00),
        ("2026-02-01", 10500.00, 10500.00),
        ("2026-03-01", 11000.00, 11000.00),
        ("2026-06-22", 13000.00, 13000.00),
    ]
    for snap_date, total_assets, net_worth in snapshots:
        c.execute(
            "INSERT INTO net_worth_snapshots "
            "(snapshot_date, total_assets, total_liabilities, net_worth, currency_ref) "
            "VALUES (?, ?, 0, ?, 'EUR')",
            (snap_date, total_assets, net_worth),
        )

    transactions = [
        ("2026-01-15", 500.00, "EUR", 500.00, "TX1", "deposit"),
        ("2026-03-15", 500.00, "EUR", 500.00, "TX2", "deposit"),
    ]
    for tx_date, amount, currency, amount_base, raw_ref, category in transactions:
        c.execute(
            "INSERT INTO transactions "
            "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
            "VALUES (?, ?, ?, ?, ?, 1.0, ?, ?)",
            (acc_id, tx_date, amount, currency, amount_base, raw_ref, category),
        )

    positions = [
        ("VWCE", "ETF",  8000.00, "ETF"),
        ("EMIM", "ETF",  3000.00, "ETF"),
        ("CASH", "CASH", 2000.00, "CASH"),
    ]
    for symbol, asset_class, market_value_base, sub_category in positions:
        c.execute(
            "INSERT INTO positions "
            "(account_id, symbol, asset_class, quantity, market_value, "
            " market_value_base, fx_rate, sub_category, currency, as_of_date) "
            "VALUES (?, ?, ?, 1, ?, ?, 1.0, ?, 'EUR', '2026-06-22')",
            (acc_id, symbol, asset_class, market_value_base, market_value_base, sub_category),
        )

    c.commit()
    return c


@pytest.fixture()
def client():
    """TestClient con dependency override: usa sqlite seedato al posto di Postgres."""
    seeded_conn = _build_seeded_conn()

    def _override_db():
        try:
            yield seeded_conn
        finally:
            pass  # la connessione viene chiusa dopo il test

    app.dependency_overrides[_get_db_connection] = _override_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()
    seeded_conn.close()


def _build_liquidity_conn() -> sqlite3.Connection:
    """Connessione sqlite seedata con conti bancari EB (per /api/liquidity).

    Seed identico a quello di test_queries.conn_liquidity: 3 conti EB (EUR/USD/CHF)
    con saldi convertiti + 1 conto IBKR escluso, e 5 movimenti bancari 2026.
    total_eur atteso = 345.00. Conto EUR su Buddy Bank, valutari su Revolut
    (per esercitare lo split by_bank: Buddy Bank 200, Revolut 145).
    """
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))

    def _acc(source, name, currency, institution, typ):
        c.execute(
            "INSERT INTO accounts (source, name, type, currency, institution) "
            "VALUES (?, ?, ?, ?, ?)",
            (source, name, typ, currency, institution),
        )
        return c.execute("SELECT last_insert_rowid()").fetchone()[0]

    eur_id = _acc("enablebanking", "EB-EUR", "EUR", "Buddy Bank", "bank")
    usd_id = _acc("enablebanking", "EB-USD", "USD", "Revolut", "bank")
    chf_id = _acc("enablebanking", "EB-CHF", "CHF", "Revolut", "bank")
    ibkr_id = _acc("ibkr", "U-BROKER", "EUR", "Interactive Brokers", "broker")

    saldi = [
        (eur_id, 200.00, "EUR", 200.00, 1.0, "2026-06-22"),
        (usd_id, 100.00, "USD", 92.00, 1.0870, "2026-06-20"),
        (chf_id, 50.00, "CHF", 53.00, 0.9434, "2026-06-21"),
        (ibkr_id, 999.99, "EUR", 999.99, 1.0, "2026-06-22"),
    ]
    for acc_id, balance, currency, balance_base, fx_rate, as_of in saldi:
        c.execute(
            "INSERT INTO balances "
            "(account_id, balance, currency, balance_base, fx_rate, as_of_date) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (acc_id, balance, currency, balance_base, fx_rate, as_of),
        )

    movimenti = [
        (eur_id, "2026-01-10", 1000.00, "EUR", 1000.00, "Datore", "Stipendio", "TOPUP", "eb:t1"),
        (eur_id, "2026-01-20", -300.00, "EUR", -300.00, "Negozio", "Spesa", "CARD_PAYMENT", "eb:t2"),
        (usd_id, "2026-02-05", -100.00, "USD", -92.00, "Amazon", "Acquisto", "CARD_PAYMENT", "eb:t3"),
        (eur_id, "2026-02-15", -50.00, "EUR", -50.00, None, "Prelievo", "ATM", "eb:t4"),
        (eur_id, "2026-03-01", 20.00, "EUR", 20.00, "Amico", "Rimborso", "TRANSFER", "eb:t5"),
    ]
    for acc_id, d, amount, currency, amount_base, cp, desc, cat, raw_ref in movimenti:
        c.execute(
            "INSERT INTO transactions "
            "(account_id, date, amount, currency, amount_base, fx_rate, "
            " counterparty, description, category, raw_ref) "
            "VALUES (?, ?, ?, ?, ?, 1.0, ?, ?, ?, ?)",
            (acc_id, d, amount, currency, amount_base, cp, desc, cat, raw_ref),
        )

    c.execute(
        "INSERT INTO transactions "
        "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
        "VALUES (?, '2026-01-05', 5000.00, 'EUR', 5000.00, 1.0, 'ibkr:dep1', 'deposit')",
        (ibkr_id,),
    )

    c.commit()
    return c


@pytest.fixture()
def client_liquidity():
    """TestClient con seed bancario EB per esercitare /api/liquidity."""
    seeded_conn = _build_liquidity_conn()

    def _override_db():
        try:
            yield seeded_conn
        finally:
            pass

    app.dependency_overrides[_get_db_connection] = _override_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()
    seeded_conn.close()


# ---------------------------------------------------------------------------
# Test /api/summary
# ---------------------------------------------------------------------------

class TestSummaryRoute:
    def test_default_range_ytd(self, client):
        resp = client.get("/api/summary")
        assert resp.status_code == 200
        data = resp.json()
        assert data["range"] == "YTD"

    def test_chiavi_presenti(self, client):
        resp = client.get("/api/summary?range=YTD")
        assert resp.status_code == 200
        data = resp.json()
        # fx_incomplete/fx_note dichiarano
        # i flussi esclusi perche' non convertibili in euro. Fanno parte del contratto:
        # un consumatore che mostra il rendimento deve poter dire che e' parziale.
        chiavi_attese = {
            "range", "nav", "versato_netto", "guadagno", "twr", "xirr", "delta_30g",
            "fx_incomplete", "fx_note",
            # Valuta in cui sono espressi gli importi
            "currency", "fx_stale", "fx_fixing_date",
            # Da quale serie NAV viene ogni tratto
            "nav_segmenti",
        }
        assert chiavi_attese == set(data.keys())

    def test_nav_corretto(self, client):
        resp = client.get("/api/summary?range=YTD")
        assert resp.status_code == 200
        assert resp.json()["nav"] == pytest.approx(13000.0)

    def test_guadagno_corretto(self, client):
        resp = client.get("/api/summary?range=YTD")
        assert resp.status_code == 200
        assert resp.json()["guadagno"] == pytest.approx(2000.0)

    def test_range_1m(self, client):
        resp = client.get("/api/summary?range=1M")
        assert resp.status_code == 200
        assert resp.json()["range"] == "1M"

    def test_range_6m(self, client):
        """Range 6M: esercita il fallback (start < primo snapshot).

        Calcolo atteso (seed, t1=2026-06-22):
          start      = 2026-06-22 - 182gg = 2025-12-22  (prima del primo snapshot)
          data_base  = 2026-01-01  nav_base = 10000.00   (primo snapshot, fallback)
          versato    = TX1(2026-01-15) + TX2(2026-03-15) = 1000.00
                       (entrambi > data_base=2026-01-01 e <= t1)
          guadagno   = 13000 - 10000 - 1000 = 2000.00
        """
        resp = client.get("/api/summary?range=6M")
        assert resp.status_code == 200
        data = resp.json()
        assert data["guadagno"] == pytest.approx(2000.0)
        assert data["versato_netto"] == pytest.approx(1000.0)

    def test_range_1a(self, client):
        resp = client.get("/api/summary?range=1A")
        assert resp.status_code == 200

    def test_range_max(self, client):
        resp = client.get("/api/summary?range=MAX")
        assert resp.status_code == 200

    def test_range_invalido_422(self, client):
        """Un range non nel Literal FastAPI → 422 Unprocessable Entity."""
        resp = client.get("/api/summary?range=PIPPO")
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Test /api/timeseries
# ---------------------------------------------------------------------------

class TestTimeseriesRoute:
    def test_default_range_ytd(self, client):
        resp = client.get("/api/timeseries")
        assert resp.status_code == 200
        assert resp.json()["range"] == "YTD"

    def test_chiavi_presenti(self, client):
        resp = client.get("/api/timeseries?range=YTD")
        assert resp.status_code == 200
        data = resp.json()
        assert "range" in data
        assert "points" in data
        assert "twr" in data

    def test_points_struttura(self, client):
        resp = client.get("/api/timeseries?range=YTD")
        assert resp.status_code == 200
        for p in resp.json()["points"]:
            assert "date" in p
            assert "value" in p
            assert "contributions" in p

    def test_twr_struttura(self, client):
        resp = client.get("/api/timeseries?range=YTD")
        assert resp.status_code == 200
        for p in resp.json()["twr"]:
            assert "date" in p
            assert "pct" in p

    def test_range_invalido_422(self, client):
        resp = client.get("/api/timeseries?range=INVALIDO")
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Test /api/allocation
# ---------------------------------------------------------------------------

class TestAllocationRoute:
    def test_status_200(self, client):
        resp = client.get("/api/allocation")
        assert resp.status_code == 200

    def test_chiavi_presenti(self, client):
        resp = client.get("/api/allocation")
        assert resp.status_code == 200
        data = resp.json()
        assert "total" in data
        assert "holdings" in data

    def test_total_corretto(self, client):
        resp = client.get("/api/allocation")
        assert resp.json()["total"] == pytest.approx(13000.0)

    def test_holdings_struttura(self, client):
        resp = client.get("/api/allocation")
        for h in resp.json()["holdings"]:
            assert "symbol" in h
            assert "sub_category" in h
            assert "value_base" in h
            assert "pct" in h

    def test_pct_sommano_100(self, client):
        resp = client.get("/api/allocation")
        pcts = [h["pct"] for h in resp.json()["holdings"]]
        assert sum(pcts) == pytest.approx(100.0, abs=0.01)


# ---------------------------------------------------------------------------
# Test /api/liquidity
# ---------------------------------------------------------------------------

class TestLiquidityRoute:
    def test_default_range_ytd(self, client_liquidity):
        resp = client_liquidity.get("/api/liquidity")
        assert resp.status_code == 200
        assert resp.json()["range"] == "YTD"

    def test_chiavi_presenti(self, client_liquidity):
        resp = client_liquidity.get("/api/liquidity?range=YTD")
        assert resp.status_code == 200
        data = resp.json()
        attese = {"range", "total_eur", "by_currency", "by_bank", "cashflow",
                  "categories", "recent", "fx_incomplete",
                  # totale neutro nella valuta `currency`
                  "total", "currency", "fx_stale", "fx_fixing_date"}
        assert attese == set(data.keys())

    def test_total_eur(self, client_liquidity):
        resp = client_liquidity.get("/api/liquidity?range=YTD")
        assert resp.json()["total_eur"] == pytest.approx(345.0)

    def test_by_currency(self, client_liquidity):
        resp = client_liquidity.get("/api/liquidity?range=YTD")
        by = {x["currency"]: x for x in resp.json()["by_currency"]}
        assert set(by.keys()) == {"EUR", "USD", "CHF"}
        assert by["USD"]["balance_eur"] == pytest.approx(92.0)

    def test_by_bank(self, client_liquidity):
        resp = client_liquidity.get("/api/liquidity?range=YTD")
        by_bank = resp.json()["by_bank"]
        # Ordinato per importo desc: Buddy Bank (200) prima di Revolut (145).
        assert [b["bank"] for b in by_bank] == ["Buddy Bank", "Revolut"]
        per_banca = {b["bank"]: b["balance_eur"] for b in by_bank}
        assert per_banca["Buddy Bank"] == pytest.approx(200.0)
        assert per_banca["Revolut"] == pytest.approx(145.0)
        assert sum(per_banca.values()) == pytest.approx(345.0)

    def test_cashflow_popolato(self, client_liquidity):
        resp = client_liquidity.get("/api/liquidity?range=YTD")
        cf = {m["month"]: m for m in resp.json()["cashflow"]}
        assert cf["2026-01"]["net_eur"] == pytest.approx(700.0)

    def test_categorie_uscite(self, client_liquidity):
        resp = client_liquidity.get("/api/liquidity?range=YTD")
        cats = {c["category"]: c["amount_eur"] for c in resp.json()["categories"]}
        assert cats["CARD_PAYMENT"] == pytest.approx(392.0)

    def test_recent_esclude_ibkr(self, client_liquidity):
        resp = client_liquidity.get("/api/liquidity?range=YTD")
        recent = resp.json()["recent"]
        assert len(recent) == 5
        assert all(m["amount"] != 5000.0 for m in recent)

    def test_recent_espone_category(self, client_liquidity):
        """Ogni movimento recente espone `category` (per l'etichetta leggibile UI)."""
        resp = client_liquidity.get("/api/liquidity?range=YTD")
        recent = resp.json()["recent"]
        assert all("category" in m for m in recent)
        # Il più recente (2026-03-01) è un TRANSFER.
        assert recent[0]["category"] == "TRANSFER"

    def test_fx_incomplete_vuoto(self, client_liquidity):
        resp = client_liquidity.get("/api/liquidity?range=YTD")
        assert resp.json()["fx_incomplete"] == []

    def test_range_invalido_422(self, client_liquidity):
        resp = client_liquidity.get("/api/liquidity?range=PIPPO")
        assert resp.status_code == 422
