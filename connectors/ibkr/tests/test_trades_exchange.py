"""La ROTTA dell'ordine (`exchange`) va conservata: e' la chiave del costo.

Perche' questo test esiste. Su IBKR **la commissione puo' dipendere dalla ROTTA** e
non solo dall'importo:

* `exchange="IBRECINV"` (investimento ricorrente) -> costo **proporzionale**;
* `exchange="NASDAQ"`/`"DARK"` (ordine in borsa) -> costo **fisso**.

Senza `exchange` in tabella il pannello dei costi puo' dire *quanto* si paga ma
non *perche'*, e nemmeno se cambiare rotta convenga: e' l'unica colonna da cui si
vede che accorpare gli acquisti NON riduce un costo proporzionale. Quindi non e'
un campo decorativo, e' quello che rende l'informazione azionabile.

Fixture SINTETICA: struttura del formato Flex, valori inventati.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.ibkr.db import DIALECT_SQLITE, write_normalized
from connectors.ibkr.normalize import normalize

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"
sqlite3.register_adapter(Decimal, str)

# (n, simbolo, assetCategory, rotta, valuta, quantita', prezzo, commissione)
_RIGHE = [
    (1, "VWCE", "STK", "IBRECINV", "EUR", "1", "100", "-1"),
    (2, "VWCE", "STK", "IBRECINV", "EUR", "2", "100", "-2"),
    (3, "VWCE", "STK", "IBRECINV", "EUR", "5", "100", "-5"),
    (4, "ACME", "STK", "NASDAQ", "USD", "1", "50", "-1"),
    (5, "FOOBAR", "STK", "DARK", "USD", "20", "50", "-1"),
    (6, "EUR.USD", "CASH", "IDEALFX", "USD", "100", "1.1", "0"),
]


def _trade(n, simbolo, categoria, rotta, valuta, quantita, prezzo, commissione) -> str:
    return (
        f'<Trade accountId="U1234567" currency="{valuta}" '
        f'fxRateToBase="{"1" if valuta == "EUR" else "0.9"}" assetCategory="{categoria}" '
        f'symbol="{simbolo}" tradeDate="202602{n:02d}" tradeID="{9000000000 + n}" '
        f'transactionID="{9100000000 + n}" exchange="{rotta}" buySell="BUY" '
        f'quantity="{quantita}" tradePrice="{prezzo}" '
        f'proceeds="{-Decimal(quantita) * Decimal(prezzo)}" ibCommission="{commissione}" '
        f'ibCommissionCurrency="{valuta}" levelOfDetail="EXECUTION" '
        f'transactionType="ExchTrade"/>')


XML = f"""<FlexQueryResponse queryName="q" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20260101" toDate="20260228">
      <EquitySummaryInBase>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="EUR"
          reportDate="20260228" cash="0" stock="1000" total="1000"/>
      </EquitySummaryInBase>
      <Trades>{"".join(_trade(*r) for r in _RIGHE)}</Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""


@pytest.fixture(scope="module")
def operazioni():
    return normalize(XML).trades


def test_la_rotta_e_conservata_su_ogni_operazione(operazioni):
    """Nessuna operazione deve perdere la propria rotta, ne' scambiarla."""
    assert {t.trade_id: t.exchange for t in operazioni} == {
        str(9000000000 + r[0]): r[3] for r in _RIGHE}


def test_la_rotta_arriva_fino_al_db():
    conn = sqlite3.connect(":memory:")
    try:
        conn.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
        write_normalized(conn, normalize(XML), dialect=DIALECT_SQLITE)
        righe = conn.execute("SELECT exchange FROM trades ORDER BY trade_id").fetchall()
        assert [r[0] for r in righe] == [r[3] for r in _RIGHE]
    finally:
        conn.close()


def test_la_rotta_ricorrente_costa_una_percentuale(operazioni):
    """Il fatto che rende azionabile il pannello: su importi diversi l'incidenza e' la
    stessa. Se fosse un minimo fisso, accorpare gli acquisti diluirebbe il costo."""
    ricorrenti = [t for t in operazioni if t.exchange == "IBRECINV"]
    assert len({t.proceeds for t in ricorrenti}) == 3
    assert {t.commission / t.proceeds for t in ricorrenti} == {Decimal("0.01")}


def test_gli_ordini_in_borsa_pagano_un_fisso_non_una_percentuale(operazioni):
    """Controprova sulla rotta opposta: stessa commissione su importi molto diversi."""
    borsa = [t for t in operazioni
             if t.exchange in ("NASDAQ", "DARK") and not t.is_fx_conversion]
    assert {t.symbol for t in borsa} == {"ACME", "FOOBAR"}
    assert len({t.proceeds for t in borsa}) == 2
    assert {t.commission for t in borsa} == {Decimal("-1")}
