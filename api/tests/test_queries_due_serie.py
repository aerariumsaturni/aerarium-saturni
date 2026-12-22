"""Due serie NAV sovrapposte (EUR e CHF) e righe a base mista

Fixture SINTETICA che simula ciò che succede con piu' serie NAV per data: la serie EUR in DB fino
al 10/01, l'export CHF che ri-dichiara dal 05/01 in poi, un versamento a base EUR e
uno a base CHF. Accettazione:
  * len(timeseries MAX) = COUNT(DISTINCT snapshot_date) in entrambe le viste;
  * nessuna data contata due volte nel versato (somma indipendente);
  * patrimonio = NAV scelto + liquidità (± 0,01);
  * `nav_segmenti` dichiara da dove viene ogni tratto.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from api import queries as q

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2] / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)
R_CHF = {date(2026, 1, 1): 0.95, date(2026, 1, 12): 0.96}
D0 = date(2026, 1, 1)


def _r(d: date) -> float:
    return R_CHF[max(k for k in R_CHF if k <= d)]


@pytest.fixture()
def conn():
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.execute("CREATE TABLE fx_rates (id INTEGER PRIMARY KEY, currency TEXT NOT NULL, "
              "date TEXT NOT NULL, rate_to_eur NUMERIC NOT NULL, UNIQUE(currency, date))")
    for d, r in R_CHF.items():
        c.execute("INSERT INTO fx_rates (currency, date, rate_to_eur) VALUES ('CHF', ?, ?)",
                  (d.isoformat(), r))
    c.execute("INSERT INTO accounts (source, name, type, currency) VALUES ('ibkr', 'U1', 'broker', 'CHF')")
    c.execute("INSERT INTO accounts (source, name, type, currency, institution) "
              "VALUES ('enablebanking', 'h1', 'bank', 'EUR', 'Revolut')")
    # serie EUR 01/01 -> 10/01; serie CHF 05/01 -> 14/01 (sovrapposte 05-10)
    for i in range(10):
        d = D0 + timedelta(days=i)
        c.execute("INSERT INTO net_worth_snapshots (snapshot_date, total_assets, net_worth, "
                  "currency_ref) VALUES (?, ?, ?, 'EUR')", (d.isoformat(), 1000 + 10 * i, 1000 + 10 * i))
    for i in range(4, 14):
        d = D0 + timedelta(days=i)
        nav = round((1000 + 10 * i) * 0.95 + 1.0, 4)   # IBKR: cambio proprio, ≠ BCE
        c.execute("INSERT INTO net_worth_snapshots (snapshot_date, total_assets, net_worth, "
                  "currency_ref) VALUES (?, ?, ?, 'CHF')", (d.isoformat(), nav, nav))
    # versamenti: uno a base EUR (prima del cambio), uno in EUR a base CHF (dopo)
    c.execute("INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
              "fx_rate, category, raw_ref, base_currency) VALUES "
              "(1, '2026-01-03', 100, 'EUR', 100, 1, 'deposit', 'ibkr:a', 'EUR')")
    c.execute("INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
              "fx_rate, category, raw_ref, base_currency) VALUES "
              "(1, '2026-01-12', 200, 'EUR', 192.4, 0.962, 'deposit', 'ibkr:b', 'CHF')")
    # liquidità bancaria: 50 EUR
    c.execute("INSERT INTO balances (account_id, balance, currency, balance_base, fx_rate, "
              "as_of_date, base_currency) VALUES (2, 50, 'EUR', 50, 1, '2026-01-14', 'EUR')")
    c.commit()
    yield c
    c.close()


def _distinte(conn) -> int:
    return conn.execute("SELECT COUNT(DISTINCT snapshot_date) FROM net_worth_snapshots").fetchone()[0]


@pytest.mark.parametrize("ccy", ["EUR", "CHF"])
def test_una_riga_per_data_nella_serie_servita(conn, ccy):
    ts = q.get_timeseries(conn, "MAX", ccy=ccy)
    date_servite = [p["date"] for p in ts["points"]]
    assert len(date_servite) == _distinte(conn) == 14
    assert len(set(date_servite)) == len(date_servite)


def test_vista_eur_nativa_fino_al_cambio_poi_chf_diviso_bce(conn):
    pts = {p["date"]: p["value"] for p in q.get_timeseries(conn, "MAX", ccy="EUR")["points"]}
    assert pts["2026-01-10"] == 1090.0                      # riga EUR, nativa
    nav_chf_11 = round(1100 * 0.95 + 1.0, 4)
    assert pts["2026-01-11"] == pytest.approx(nav_chf_11 / 0.95, abs=1e-9)
    assert pts["2026-01-14"] == pytest.approx(round(1130 * 0.95 + 1.0, 4) / 0.96, abs=1e-9)


def test_vista_chf_nativa_dove_esiste(conn):
    pts = {p["date"]: p["value"] for p in q.get_timeseries(conn, "MAX", ccy="CHF")["points"]}
    assert pts["2026-01-04"] == pytest.approx(1030 * 0.95, abs=1e-9)   # EUR x BCE
    assert pts["2026-01-05"] == round(1040 * 0.95 + 1.0, 4)            # CHF IBKR, esatto


def test_nav_segmenti_dichiara_le_cuciture(conn):
    eur = q.get_timeseries(conn, "MAX", ccy="EUR")["nav_segmenti"]
    assert eur == [
        {"dal": "2026-01-01", "al": "2026-01-10", "valuta_origine": "EUR", "nativa": True},
        {"dal": "2026-01-11", "al": "2026-01-14", "valuta_origine": "CHF", "nativa": False},
    ]
    chf = q.get_summary(conn, "MAX", ccy="CHF")["nav_segmenti"]
    assert chf == [
        {"dal": "2026-01-01", "al": "2026-01-04", "valuta_origine": "EUR", "nativa": False},
        {"dal": "2026-01-05", "al": "2026-01-14", "valuta_origine": "CHF", "nativa": True},
    ]


@pytest.mark.parametrize("ccy, atteso", [
    # EUR: 100 (base EUR) + 200 (nativo EUR, scorciatoia nativa)
    ("EUR", 300.0),
    # CHF: 100 x R(CHF, 03/01) + 192,4 (base CHF, scorciatoia di base)
    ("CHF", 100 * 0.95 + 192.4),
])
def test_versato_conta_ogni_flusso_una_volta(conn, ccy, atteso):
    s = q.get_summary(conn, "MAX", ccy=ccy)
    assert s["versato_netto"] == pytest.approx(atteso, abs=0.01)
    # somma indipendente in SQL: una riga per versamento, mai per snapshot
    n = conn.execute("SELECT COUNT(*) FROM transactions WHERE category='deposit'").fetchone()[0]
    assert n == 2
    ts = q.get_timeseries(conn, "MAX", ccy=ccy)
    assert ts["points"][-1]["contributions"] == pytest.approx(atteso, abs=0.01)


@pytest.mark.parametrize("ccy", ["EUR", "CHF"])
def test_patrimonio_e_nav_scelto_piu_liquidita(conn, ccy):
    fire = q.get_fire(conn, spese_annue=10_000.0, contributo_mensile=100.0, ccy=ccy)
    nav = q.get_summary(conn, "MAX", ccy=ccy)["nav"]
    liq = q.get_liquidity(conn, "MAX", ccy=ccy)["total"]
    assert fire["patrimonio"] == pytest.approx(nav + liq, abs=0.01)
    if ccy == "CHF":
        assert nav == round(1130 * 0.95 + 1.0, 4)            # riga CHF nativa
        assert liq == pytest.approx(50 * _r(date(2026, 1, 14)), abs=1e-9)
    else:
        assert liq == 50.0


def test_fx_stale_in_vista_eur_considera_il_fixing_chf(conn):
    # vista EUR, ultimo dato 14/01 convertito col fixing CHF del 12/01: non stale
    s = q.get_summary(conn, "MAX", ccy="EUR")
    assert s["fx_stale"] is False and s["fx_fixing_date"] == "2026-01-12"
