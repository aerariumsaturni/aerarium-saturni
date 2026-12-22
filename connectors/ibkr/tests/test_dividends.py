"""Test dei dividendi e ritenute dal Flex XML (categorie DIVIDEND / DIVIDEND_TAX).

Fixture sintetica (valori inventati) nel formato Flex: CashTransaction type="Dividends" e type="Withholding Tax", stesso
contratto dei depositi (transactionID, isin, symbol, amount, currency,
fxRateToBase, settleDate, dateTime, description, dividendType).

Confine : il dividendo pre-cutoff è rifiutato dal path live
(normalize_for_live); quello post-cutoff è rifiutato dal backfill
(prepare_backfill). Idempotenza: due scritture = stessi conteggi.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.ibkr.backfill import prepare_backfill
from connectors.ibkr.db import DIALECT_SQLITE, write_normalized
from connectors.ibkr.normalize import normalize
from connectors.ibkr.run import normalize_for_live

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"

# sqlite3 non gestisce nativamente Decimal: adapter solo per lo stand-in di test.
sqlite3.register_adapter(Decimal, str)

# Fixture nel formato Flex: 1 dividendo 2025 (pre-cutoff), 1 ritenuta 2025,
# 1 dividendo 2026 (post-cutoff), 1 ritenuta 2026, 1 deposito 2026, e un
# "Payment In Lieu Of Dividends" che NON deve essere catturato (match esatto).
DIVIDENDS_XML = """<FlexQueryResponse queryName="q" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20250401" toDate="20260410">
      <!-- la base dichiarata (EUR) qualifica amount_base/fx_rate delle righe -->
      <EquitySummaryInBase>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="EUR" reportDate="20260410" total="1000" cash="0" stock="1000"/>
      </EquitySummaryInBase>
      <CashTransactions>
        <CashTransaction accountId="U1234567" currency="USD" fxRateToBase="0.8"
          assetCategory="STK" subCategory="COMMON" symbol="ACME"
          description="ACME(US0000000001) CASH DIVIDEND USD 0.50 PER SHARE (Ordinary Dividend)"
          isin="US0000000001" securityID="US0000000001" securityIDType="ISIN"
          dateTime="20251006;120000" settleDate="20251006" amount="5.00"
          type="Dividends" dividendType="Ordinary Dividend"
          transactionID="9200000001" reportDate="20251007" levelOfDetail="DETAIL"/>
        <CashTransaction accountId="U1234567" currency="USD" fxRateToBase="0.8"
          assetCategory="STK" subCategory="COMMON" symbol="ACME"
          description="ACME(US0000000001) CASH DIVIDEND USD 0.50 PER SHARE - US TAX"
          isin="US0000000001" securityID="US0000000001" securityIDType="ISIN"
          dateTime="20251006;120000" settleDate="20251006" amount="-0.75"
          type="Withholding Tax" dividendType=""
          transactionID="9200000002" reportDate="20251007" levelOfDetail="DETAIL"/>
        <CashTransaction accountId="U1234567" currency="USD" fxRateToBase="0.9"
          assetCategory="STK" subCategory="COMMON" symbol="FOOBAR"
          description="FOOBAR(US0000000002) CASH DIVIDEND USD 2.00 PER SHARE (Ordinary Dividend)"
          isin="US0000000002" securityID="US0000000002" securityIDType="ISIN"
          dateTime="20260204;120000" settleDate="20260204" amount="10.00"
          type="Dividends" dividendType="Ordinary Dividend"
          transactionID="9200000003" reportDate="20260204" levelOfDetail="DETAIL"/>
        <CashTransaction accountId="U1234567" currency="USD" fxRateToBase="0.9"
          assetCategory="STK" subCategory="COMMON" symbol="FOOBAR"
          description="FOOBAR(US0000000002) CASH DIVIDEND USD 2.00 PER SHARE - US TAX"
          isin="US0000000002" securityID="US0000000002" securityIDType="ISIN"
          dateTime="20260204;120000" settleDate="20260204" amount="-1.50"
          type="Withholding Tax" dividendType=""
          transactionID="9200000004" reportDate="20260204" levelOfDetail="DETAIL"/>
        <CashTransaction accountId="U1234567" currency="EUR" fxRateToBase="1"
          description="CASH RECEIPTS / ELECTRONIC FUND TRANSFERS"
          dateTime="20260112" settleDate="20260112" amount="1000"
          type="Deposits/Withdrawals" transactionID="9200000005"
          reportDate="20260112" levelOfDetail="DETAIL"/>
        <CashTransaction accountId="U1234567" currency="USD" fxRateToBase="0.9"
          symbol="XYZ" description="PAYMENT IN LIEU (borrowed shares)"
          dateTime="20260320;120000" settleDate="20260320" amount="0.50"
          type="Payment In Lieu Of Dividends" transactionID="9000000001"
          reportDate="20260320" levelOfDetail="DETAIL"/>
      </CashTransactions>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""


def _by_ref(data):
    return {t.raw_ref: t for t in data.transactions}


# --- Parser -------------------------------------------------------------------

def test_normalize_parses_dividends_and_withholding_tax():
    data = normalize(DIVIDENDS_XML)
    txs = _by_ref(data)
    # 2 dividendi + 2 ritenute + 1 deposito (il payment-in-lieu è escluso)
    assert len(txs) == 5

    div = txs["ibkr:9200000001"]
    assert div.category == "DIVIDEND"
    assert div.symbol == "ACME"
    assert div.amount == Decimal("5.00")
    assert div.currency == "USD"
    assert div.date == date(2025, 10, 6)
    # amount_base = amount * fxRateToBase della riga (stessa regola dei depositi)
    assert div.amount_base == Decimal("5.00") * Decimal("0.8")
    assert div.fx_rate == Decimal("0.8")

    tax = txs["ibkr:9200000002"]
    assert tax.category == "DIVIDEND_TAX"
    assert tax.symbol == "ACME"
    # ritenuta = importo NEGATIVO, com'è nel dato (non si inverte il segno)
    assert tax.amount == Decimal("-0.75")
    assert tax.amount_base == Decimal("-0.75") * Decimal("0.8")


def test_deposit_logic_untouched():
    """La riga Deposits/Withdrawals resta un deposit (logica esistente intatta)."""
    data = normalize(DIVIDENDS_XML)
    dep = _by_ref(data)["ibkr:9200000005"]
    assert dep.category == "deposit"
    assert dep.amount == Decimal("1000")
    assert dep.symbol is None


def test_payment_in_lieu_not_captured():
    """Match ESATTO sul type: "Payment In Lieu Of Dividends" contiene la parola
    "Dividends" ma NON è un dividendo ordinario — non deve entrare (non si
    inventa una categoria; se un giorno servirà, sarà un'estensione esplicita)."""
    data = normalize(DIVIDENDS_XML)
    assert "ibkr:9000000001" not in _by_ref(data)


def test_dividend_summary_rows_skipped():
    """Le righe aggregate SUMMARY non producono transazioni (come per i depositi)."""
    xml = DIVIDENDS_XML.replace(
        'transactionID="9200000001" reportDate="20251007" levelOfDetail="DETAIL"',
        'transactionID="9200000001" reportDate="20251007" levelOfDetail="SUMMARY"',
    )
    data = normalize(xml)
    assert "ibkr:9200000001" not in _by_ref(data)


# --- Confine di immutabilita' (guard) ---------------------------------------------------

def test_live_path_rejects_pre_cutoff_dividend():
    """Il path live (normalize_for_live) scarta il dividendo 2025: lo storico
    pre-cutoff è di competenza ESCLUSIVA del backfill."""
    data = normalize_for_live(DIVIDENDS_XML)
    refs = _by_ref(data)
    assert "ibkr:9200000001" not in refs  # dividendo 2025-10-06: fuori
    assert "ibkr:9200000002" not in refs  # ritenuta 2025-10-06: fuori
    assert "ibkr:9200000003" in refs      # dividendo 2026-02-04: dentro
    assert "ibkr:9200000004" in refs      # ritenuta 2026-02-04: dentro


def test_backfill_rejects_post_cutoff_dividend(tmp_path):
    """Il backfill (prepare_backfill) scarta il dividendo 2026: il presente è di
    competenza esclusiva del job live."""
    p = tmp_path / "flex.xml"
    p.write_text(DIVIDENDS_XML, encoding="utf-8")
    data = prepare_backfill([p])
    refs = _by_ref(data)
    assert "ibkr:9200000001" in refs      # dividendo 2025: dentro
    assert "ibkr:9200000002" in refs      # ritenuta 2025: dentro
    assert "ibkr:9200000003" not in refs  # dividendo 2026: fuori
    assert "ibkr:9200000005" not in refs  # deposito 2026: fuori


# --- Idempotenza + persistenza -------------------------------------------------

@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def test_dividends_written_idempotently(conn):
    """Due import identici = stessi conteggi, nessun duplicato (upsert su raw_ref).
    Il symbol finisce in counterparty (serve al by_symbol dell'API)."""
    data = normalize(DIVIDENDS_XML)
    c1 = write_normalized(conn, data, dialect=DIALECT_SQLITE)
    c2 = write_normalized(conn, data, dialect=DIALECT_SQLITE)
    assert c1["transactions"] == 5 and c2["transactions"] == 5
    n = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    assert n == 5

    rows = conn.execute(
        "SELECT counterparty, category FROM transactions WHERE category='DIVIDEND' "
        "ORDER BY raw_ref"
    ).fetchall()
    assert rows == [("ACME", "DIVIDEND"), ("FOOBAR", "DIVIDEND")]
    # i depositi mantengono counterparty='IBKR' (comportamento esistente)
    dep = conn.execute(
        "SELECT counterparty FROM transactions WHERE category='deposit'"
    ).fetchone()
    assert dep[0] == "IBKR"
