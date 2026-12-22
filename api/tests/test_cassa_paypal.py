"""PayPal in CASSA: due righe «PayPal EUR» e «PayPal USD».

Registro sintetico di test_cassa.build_conn() (oggi = 2026-03-20) + il conto PayPal
INVENTATO di `connectors/enablebanking/tests/paypal_fixture.py`, scritto col connettore vero.
La riga USD resta visibile anche a saldo 0 (scelta di prodotto).
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from api.cassa import get_cassa
from api.queries import get_liquidity
from api.tests.test_cassa import OGGI, build_conn
from connectors.enablebanking.db import DIALECT_SQLITE, write_normalized
from connectors.enablebanking.normalize import NormalizedData, aggiungi_conto, normalize_conto
from connectors.enablebanking.tests import paypal_fixture as pp

R_USD = 1.25


def _scrivi(c, balances: dict, oggi: date) -> None:
    data = NormalizedData(fetch_date=oggi)
    aggiungi_conto(data, normalize_conto(pp.details(), balances, {"transactions": []}, oggi))
    write_normalized(c, data, dialect=DIALECT_SQLITE)


@pytest.fixture()
def conn():
    c = build_conn()
    d = date(2025, 1, 1)
    while d <= OGGI:
        c.execute("INSERT INTO fx_rates (currency, date, rate_to_eur) VALUES ('USD', ?, ?)",
                  (d.isoformat(), R_USD))
        d += timedelta(days=1)
    c.commit()
    yield c
    c.close()


def test_due_righe_paypal_in_cassa(conn):
    prima = get_cassa(conn, "EUR", oggi=OGGI)
    _scrivi(conn, pp.balances(), OGGI)
    r = get_cassa(conn, "EUR", oggi=OGGI)
    per_nome = {a["name"]: a for a in r["accounts"]}
    assert per_nome["PayPal EUR"]["balance"] == pytest.approx(120.0)
    assert per_nome["PayPal USD"]["balance"] == pytest.approx(15.0)
    assert per_nome["PayPal USD"]["balance_value"] == pytest.approx(15.0 / R_USD)
    assert per_nome["PayPal EUR"]["bank"] == "PayPal"
    assert r["n_accounts"] == prima["n_accounts"] + 2
    assert r["total"] == pytest.approx(prima["total"] + 120.0 + 15.0 / R_USD)
    assert pp.HASH_PAYPAL not in str(r)                     # nome tecnico mai esposto


def test_usd_a_zero_resta_visibile(conn):
    _scrivi(conn, pp.balances(), OGGI - timedelta(days=1))
    _scrivi(conn, pp.balances(solo_eur=True), OGGI)          # USD scomparso dalla risposta
    r = get_cassa(conn, "EUR", oggi=OGGI)
    usd = {a["name"]: a for a in r["accounts"]}["PayPal USD"]
    assert usd["balance"] == 0.0
    assert usd["balance_date"] == OGGI.isoformat()


def test_parita_totale_cassa_liquidity_con_paypal(conn):
    _scrivi(conn, pp.balances(), OGGI)
    r = get_cassa(conn, "EUR", oggi=OGGI)
    liq = get_liquidity(conn, "1M", ccy="EUR")
    assert r["total"] == pytest.approx(liq["total"])
