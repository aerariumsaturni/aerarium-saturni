"""Test di get_benchmark (api/queries.py) e della route GET /api/benchmark.

Seed sqlite in-memory quadrato a mano:
- NAV: 2026-01-02 = 10.000, 2026-02-02 = 11.000, con un deposito di 500 il
  2026-01-15 -> l'indice TWR (start-of-day) del 02-02 vale
  11000/(10000+500) = 1.047619... La curva "portfolio" DEVE uscire dall'indice
  TWR (fonte di verità), non dal NAV grezzo: 100 -> ~104.76, non 110.
- MSCI_ACWI_NR_EUR (EUR): 140 -> 147 => 100 -> 105.
- MSCI_USA_NR_EUR  (EUR): 6000 -> 6600 => 100 -> 110.
- La conversione BCE al layer di lettura resta (difensiva: se una serie
  arrivasse in valuta diversa da EUR); la si prova con righe USD inserite ad hoc
  (tasso 1.2 del giorno esatto e fallback 1.1 «più recente <= data»).
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app, _get_db_connection
from api.queries import get_benchmark

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)

# Tabelle aggiuntive non presenti nello schema stand-in IBKR: stessa chiave del
# Postgres reale (migrazioni 003 e 004).
_EXTRA_SCHEMA = """
CREATE TABLE fx_rates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    currency    TEXT NOT NULL,
    date        TEXT NOT NULL,
    rate_to_eur NUMERIC NOT NULL,
    imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (currency, date)
);
CREATE TABLE benchmark_prices (
    symbol      TEXT NOT NULL,
    date        TEXT NOT NULL,
    close       NUMERIC NOT NULL,
    currency    TEXT NOT NULL,
    source      TEXT NOT NULL,
    imported_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (symbol, date)
);
"""


def _build_conn(*, with_benchmarks: bool = True) -> sqlite3.Connection:
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.executescript(_EXTRA_SCHEMA)

    c.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        "VALUES ('ibkr', 'Test Account', 'broker', 'EUR', 'IBKR')"
    )
    acc_id = c.execute("SELECT last_insert_rowid()").fetchone()[0]

    for snap_date, nav in [("2026-01-02", 10000.0), ("2026-02-02", 11000.0)]:
        c.execute(
            "INSERT INTO net_worth_snapshots "
            "(snapshot_date, total_assets, total_liabilities, net_worth, currency_ref) "
            "VALUES (?, ?, 0, ?, 'EUR')",
            (snap_date, nav, nav),
        )
    c.execute(
        "INSERT INTO transactions "
        "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
        "VALUES (?, '2026-01-15', 500.0, 'EUR', 500.0, 1.0, 'TXB1', 'deposit')",
        (acc_id,),
    )

    if with_benchmarks:
        prezzi = [
            ("MSCI_ACWI_NR_EUR", "2026-01-02", 140.0, "EUR"),
            ("MSCI_ACWI_NR_EUR", "2026-02-02", 147.0, "EUR"),
            # punto DOPO l'ultimo NAV: va troncato (finestra comune)
            ("MSCI_ACWI_NR_EUR", "2026-02-05", 150.0, "EUR"),
            ("MSCI_USA_NR_EUR", "2026-01-02", 6000.0, "EUR"),
            ("MSCI_USA_NR_EUR", "2026-02-02", 6600.0, "EUR"),
        ]
        for symbol, d, close, ccy in prezzi:
            c.execute(
                "INSERT INTO benchmark_prices (symbol, date, close, currency, source) "
                "VALUES (?, ?, ?, ?, 'msci')",
                (symbol, d, close, ccy),
            )
        # USD: tasso esatto il 02-01; per il 02-02 non c'è -> fallback al 2026-02-01
        for d, rate in [("2026-01-02", 1.2), ("2026-02-01", 1.1)]:
            c.execute(
                "INSERT INTO fx_rates (currency, date, rate_to_eur) "
                "VALUES ('USD', ?, ?)",
                (d, rate),
            )

    c.commit()
    return c


@pytest.fixture()
def conn():
    c = _build_conn()
    yield c
    c.close()


def _series(result: dict, key: str) -> dict:
    match = [s for s in result["series"] if s["key"] == key]
    assert match, f"serie '{key}' assente: {[s['key'] for s in result['series']]}"
    return match[0]


# ---------------------------------------------------------------------------
# get_benchmark (data-layer)
# ---------------------------------------------------------------------------


class TestGetBenchmark:
    def test_shape_and_series_order(self, conn):
        out = get_benchmark(conn, "YTD")
        # "currency" (valuta di visualizzazione)
        assert set(out.keys()) == {"range", "series", "fx_incomplete", "currency",
                                   "fx_stale", "fx_fixing_date",
                                   "nav_segmenti"}  # additiva
        assert out["range"] == "YTD"
        assert [s["key"] for s in out["series"]] == [
            "portfolio", "MSCI_ACWI_NR_EUR", "MSCI_USA_NR_EUR",
        ]
        # l'etichetta dice che è un INDICE, non l'ETF
        assert [s["label"] for s in out["series"]] == [
            "Portafoglio (TWR)",
            "MSCI ACWI Net Return EUR",
            "MSCI USA Net Return EUR",
        ]

    def test_portfolio_is_twr_index_rebased(self, conn):
        """La curva portafoglio esce dall'indice TWR (deposito neutralizzato),
        NON dal NAV grezzo: 11000/(10000+500) -> ~104.76, non 110."""
        pts = _series(get_benchmark(conn, "YTD"), "portfolio")["points"]
        assert pts[0] == {"date": "2026-01-02", "value": 100.0}
        assert pts[-1]["date"] == "2026-02-02"
        assert pts[-1]["value"] == pytest.approx(104.7619, abs=1e-3)

    def test_acwi_rebased_in_eur(self, conn):
        pts = _series(get_benchmark(conn, "YTD"), "MSCI_ACWI_NR_EUR")["points"]
        assert pts[0] == {"date": "2026-01-02", "value": 100.0}
        assert pts[1]["value"] == pytest.approx(105.0)

    def test_usa_eur_levels_used_as_is(self, conn):
        """Livelli MSCI già in EUR: nessuna conversione (6000 -> 6600 = +10%)."""
        pts = _series(get_benchmark(conn, "YTD"), "MSCI_USA_NR_EUR")["points"]
        assert pts[0] == {"date": "2026-01-02", "value": 100.0}
        assert pts[1]["value"] == pytest.approx(110.0)

    def test_non_eur_row_still_converted_with_fallback_rate(self, conn):
        """Difensivo: se una riga arrivasse in USD, si converte col tasso BCE del
        giorno (1.2) o col più recente <= data (1.1 del 02-01 per il 02-02)."""
        conn.execute("UPDATE benchmark_prices SET currency='USD' "
                     "WHERE symbol='MSCI_USA_NR_EUR'")
        conn.commit()
        pts = _series(get_benchmark(conn, "YTD"), "MSCI_USA_NR_EUR")["points"]
        # 6000/1.2 = 5000 EUR (base); 6600/1.1 = 6000 EUR -> +20%
        assert pts[0] == {"date": "2026-01-02", "value": 100.0}
        assert pts[1]["value"] == pytest.approx(120.0)

    def test_benchmark_truncated_at_last_nav(self, conn):
        """Il punto ACWI del 2026-02-05 (dopo l'ultimo NAV) non entra: le curve
        si confrontano sulla stessa finestra."""
        pts = _series(get_benchmark(conn, "YTD"), "MSCI_ACWI_NR_EUR")["points"]
        assert [p["date"] for p in pts] == ["2026-01-02", "2026-02-02"]

    def test_fx_complete_when_all_rates_available(self, conn):
        assert get_benchmark(conn, "YTD")["fx_incomplete"] is False

    def test_fx_incomplete_when_rate_missing(self, conn):
        """Un prezzo USD senza NESSUN tasso <= data viene scartato (non si inventa
        mai) e fx_incomplete diventa True."""
        conn.execute(
            "INSERT INTO benchmark_prices (symbol, date, close, currency, source) "
            "VALUES ('MSCI_USA_NR_EUR', '2026-01-01', 5900.0, 'USD', 'msci')"
        )
        conn.commit()
        out = get_benchmark(conn, "YTD")
        assert out["fx_incomplete"] is True
        pts = _series(out, "MSCI_USA_NR_EUR")["points"]
        # il punto non convertibile è escluso; la base resta il 2026-01-02
        assert pts[0] == {"date": "2026-01-02", "value": 100.0}

    def test_empty_benchmark_table_gives_empty_points(self):
        c = _build_conn(with_benchmarks=False)
        try:
            out = get_benchmark(c, "MAX")
            assert _series(out, "MSCI_ACWI_NR_EUR")["points"] == []
            assert _series(out, "MSCI_USA_NR_EUR")["points"] == []
            # il portafoglio resta pieno (serie indipendenti)
            assert len(_series(out, "portfolio")["points"]) == 2
        finally:
            c.close()

    def test_no_navs_gives_empty_series(self):
        sqlite3.register_adapter(Decimal, str)
        c = sqlite3.connect(":memory:", check_same_thread=False)
        c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
        c.executescript(_EXTRA_SCHEMA)
        try:
            out = get_benchmark(c, "YTD")
            assert out["series"] == []
            assert out["fx_incomplete"] is False
        finally:
            c.close()

    def test_invalid_range_raises(self, conn):
        with pytest.raises(ValueError):
            get_benchmark(conn, "3M")


# ---------------------------------------------------------------------------
# Route GET /api/benchmark
# ---------------------------------------------------------------------------


@pytest.fixture()
def client(conn):
    def _override_db():
        yield conn

    app.dependency_overrides[_get_db_connection] = _override_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


class TestBenchmarkRoute:
    def test_route_ok(self, client):
        r = client.get("/api/benchmark?range=YTD")
        assert r.status_code == 200
        body = r.json()
        assert body["range"] == "YTD"
        assert [s["key"] for s in body["series"]] == [
            "portfolio", "MSCI_ACWI_NR_EUR", "MSCI_USA_NR_EUR",
        ]
        assert body["fx_incomplete"] is False
        primo = body["series"][0]["points"][0]
        assert set(primo.keys()) == {"date", "value"}
        assert primo["value"] == 100.0

    def test_route_default_range_is_ytd(self, client):
        r = client.get("/api/benchmark")
        assert r.status_code == 200
        assert r.json()["range"] == "YTD"

    def test_route_invalid_range_422(self, client):
        assert client.get("/api/benchmark?range=XX").status_code == 422
