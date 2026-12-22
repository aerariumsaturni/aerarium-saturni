"""MAX parte dal primo investimento, non dall'apertura del conto.

Seed: conto aperto a gennaio con un versamento lasciato in contanti, primo acquisto
il 2025-05-13. Durante l'attesa il NAV scende (2000 -> 1980, come una cassa ferma vista
in un'altra valuta): quel tratto NON e' rendimento di investimento.

  Snapshot NAV (EUR):              Flussi:                Trade:
    2025-01-07      0.00             2025-01-13 +2000       2025-05-13 BUY EXMPL
    2025-01-13   2000.00             2025-09-15 +4000
    2025-05-12   1980.00
    2025-05-13   1980.00
    2025-07-01   2178.00   (+10%)
    2025-10-01   6600.00

  MAX, prestazioni (base 2025-05-12, NAV 1980):
    TWR = 2178/1980 * 6600/(2178+4000) - 1 = 1.1 * 1.068307... - 1
  MAX, soldi: versato = TUTTI i flussi (6000, anche il versamento gia' dentro il primo
  snapshot del 13/01), base = NAV del primo snapshot meno quei flussi (0): guadagno 600.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from api.queries import get_benchmark, get_summary, get_timeseries, inizio_investimenti

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2] / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)

TWR_ATTESO = 2178 / 1980 * 6600 / (2178 + 4000) - 1


def _conn(con_trade: bool = True):
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.execute("CREATE TABLE IF NOT EXISTS fx_rates (id INTEGER PRIMARY KEY AUTOINCREMENT, "
              "currency TEXT NOT NULL, date TEXT NOT NULL, rate_to_eur NUMERIC NOT NULL, "
              "imported_at TEXT, UNIQUE (currency, date))")
    c.execute("CREATE TABLE IF NOT EXISTS benchmark_prices (symbol TEXT NOT NULL, date TEXT NOT NULL, "
              "close NUMERIC NOT NULL, currency TEXT NOT NULL, source TEXT NOT NULL, "
              "imported_at TEXT, PRIMARY KEY (symbol, date))")
    c.execute("INSERT INTO accounts (source, name, type, currency, institution) "
              "VALUES ('ibkr', 'Test', 'broker', 'EUR', 'IBKR')")
    acc = c.execute("SELECT last_insert_rowid()").fetchone()[0]
    for d, v in [("2025-01-07", 0.0), ("2025-01-13", 2000.0), ("2025-05-12", 1980.0),
                 ("2025-05-13", 1980.0), ("2025-07-01", 2178.0), ("2025-10-01", 6600.0)]:
        c.execute("INSERT INTO net_worth_snapshots (snapshot_date, total_assets, "
                  "total_liabilities, net_worth, currency_ref) VALUES (?, ?, 0, ?, 'EUR')", (d, v, v))
    for d, a, ref in [("2025-01-13", 2000.0, "TX1"), ("2025-09-15", 4000.0, "TX2")]:
        c.execute("INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
                  "fx_rate, raw_ref, category) VALUES (?, ?, ?, 'EUR', ?, 1.0, ?, 'deposit')",
                  (acc, d, a, a, ref))
    # un cambio valuta PRIMA del primo acquisto: non e' un investimento
    c.execute("INSERT INTO trades (account_id, trade_id, trade_date, symbol, asset_category, "
              "currency, is_fx_conversion) VALUES (?, 'FX1', '2025-02-20', 'EUR.CHF', 'CASH', 'EUR', 1)",
              (acc,))
    if con_trade:
        c.execute("INSERT INTO trades (account_id, trade_id, trade_date, symbol, asset_category, "
                  "buy_sell, quantity, currency) VALUES (?, 'T1', '2025-05-13', 'EXMPL', 'STK', "
                  "'BUY', 1, 'EUR')", (acc,))
    c.commit()
    return c


@pytest.fixture()
def conn():
    c = _conn()
    yield c
    c.close()


def test_inizio_investimenti_primo_acquisto_titoli(conn):
    assert inizio_investimenti(conn) == date(2025, 5, 13)


def test_inizio_investimenti_senza_acquisti_none():
    c = _conn(con_trade=False)
    assert inizio_investimenti(c) is None


def test_max_prestazioni_dal_primo_investimento(conn):
    s = get_summary(conn, "MAX")
    assert s["twr"] == pytest.approx(TWR_ATTESO)


def test_max_soldi_dall_origine(conn):
    s = get_summary(conn, "MAX")
    assert s["versato_netto"] == pytest.approx(6000.0)
    assert s["guadagno"] == pytest.approx(600.0)
    assert s["nav"] == pytest.approx(6600.0)


def test_max_grafici_dal_giorno_prima_del_primo_acquisto(conn):
    b = get_benchmark(conn, "MAX")
    port = next(x for x in b["series"] if x["key"] == "portfolio")
    assert port["points"][0] == {"date": "2025-05-12", "value": pytest.approx(100.0)}
    ts = get_timeseries(conn, "MAX")
    assert ts["points"][0]["date"] == "2025-05-12"


def test_max_senza_acquisti_come_prima():
    c = _conn(con_trade=False)
    s = get_summary(c, "MAX")
    # dall'apertura: il calo 2000 -> 1980 della cassa ferma entra nel TWR
    # (lo snapshot a NAV 0 del 07/01 e' scartato: la serie parte dal 13/01)
    assert s["twr"] == pytest.approx(0.99 * TWR_ATTESO + 0.99 - 1)
    assert get_timeseries(c, "MAX")["points"][0]["date"] == "2025-01-13"


def test_max_storico_parziale_guadagno_invariato():
    # primo snapshot con valore SENZA versamenti registrati (storico parziale):
    # versato = solo i flussi noti, guadagno come sempre NAV - NAV base - versato.
    c = _conn()
    c.execute("DELETE FROM transactions WHERE raw_ref = 'TX1'")
    s = get_summary(c, "MAX")
    assert s["versato_netto"] == pytest.approx(4000.0)
    assert s["guadagno"] == pytest.approx(6600 - 2000 - 4000)
