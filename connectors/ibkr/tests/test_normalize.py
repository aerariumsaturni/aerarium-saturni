"""Test di normalize() contro la fixture XML verificata.

Verifica: 3 posizioni, NAV = total dell'EquitySummary, balances per valuta,
valuta nativa preservata, mapping campi corretto, gestione BASE_SUMMARY.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from connectors.ibkr.normalize import normalize


def test_normalize_three_positions(sample_xml):
    data = normalize(sample_xml)
    assert len(data.positions) == 3
    symbols = {p.symbol for p in data.positions}
    assert symbols == {"VWCE", "AAPL", "IWDA"}


def test_position_field_mapping(sample_xml):
    data = normalize(sample_xml)
    by_symbol = {p.symbol: p for p in data.positions}

    vwce = by_symbol["VWCE"]
    # symbol, assetCategory -> asset_class, position -> quantity
    assert vwce.asset_class == "STK"
    assert vwce.quantity == Decimal("450")
    # costBasisPrice -> avg_cost, positionValue -> market_value
    assert vwce.avg_cost == Decimal("102.10")
    assert vwce.market_value == Decimal("53289.00")
    # valuta NATIVA preservata (USD, non convertita in base EUR)
    assert vwce.currency == "USD"
    # reportDate -> as_of_date
    assert vwce.as_of_date == date(2026, 6, 20)
    # isin best-effort + conid
    assert vwce.isin == "IE00BK5BQT80"
    assert vwce.conid == "312154871"


def test_position_base_currency_and_subcategory(sample_xml):
    """Arricchimento: market_value_base, fx_rate, sub_category valorizzati."""
    data = normalize(sample_xml)
    by_symbol = {p.symbol: p for p in data.positions}

    vwce = by_symbol["VWCE"]  # USD -> base EUR
    assert vwce.market_value_base == Decimal("49025.88")  # da positionValueInBase
    assert vwce.fx_rate == Decimal("0.92")                # da fxRateToBase
    assert vwce.sub_category == "ETF"                     # da subCategory -> ETF

    aapl = by_symbol["AAPL"]
    assert aapl.sub_category == "COMMON"                  # azione singola, non ETF
    assert aapl.market_value_base == Decimal("15790.88")

    iwda = by_symbol["IWDA"]  # già in EUR: base == nativo, cambio 1
    assert iwda.market_value_base == Decimal("19694.00")
    assert iwda.fx_rate == Decimal("1")
    assert iwda.sub_category == "ETF"


def test_market_value_base_fallback_when_attribute_missing():
    """Export che non la espone: senza positionValueInBase si calcola da
    positionValue * fxRateToBase (definizione del valore in base)."""
    xml = (
        '<FlexQueryResponse queryName="q" type="AF"><FlexStatements count="1">'
        '<FlexStatement accountId="U1" fromDate="20260620" toDate="20260620">'
        '<OpenPositions>'
        # NB: niente positionValueInBase, come in alcuni export
        '<OpenPosition accountId="U1" currency="USD" fxRateToBase="0.5" '
        'reportDate="20260620" symbol="XYZ" position="10" '
        'positionValue="200.00" assetCategory="STK" subCategory="COMMON" />'
        '</OpenPositions></FlexStatement></FlexStatements></FlexQueryResponse>'
    )
    data = normalize(xml)
    assert len(data.positions) == 1
    p = data.positions[0]
    # 200.00 * 0.5 = 100.00
    assert p.market_value_base == Decimal("100.000")
    assert p.market_value == Decimal("200.00")  # nativo preservato
    assert p.fx_rate == Decimal("0.5")


def test_native_currency_preserved(sample_xml):
    data = normalize(sample_xml)
    by_symbol = {p.symbol: p for p in data.positions}
    # IWDA è in EUR, AAPL/VWCE in USD: nessuna conversione
    assert by_symbol["IWDA"].currency == "EUR"
    assert by_symbol["AAPL"].currency == "USD"


def test_nav_snapshot_uses_total(sample_xml):
    """Lo snapshot CORRENTE (ultima data) usa `total` come NAV, con cash/stock."""
    data = normalize(sample_xml)
    # snapshot corrente = quello con la data massima
    snap = max(data.snapshots, key=lambda s: s.snapshot_date)
    # NAV = total dell'EquitySummaryByReportDateInBase del giorno corrente
    assert snap.total_assets == Decimal("99863.75")
    assert snap.cash == Decimal("15230.45")
    assert snap.stock == Decimal("84510.20")
    assert snap.currency_ref == "EUR"
    assert snap.snapshot_date == date(2026, 6, 20)


def test_nav_history_one_snapshot_per_report_date(sample_xml):
    """STORICO: un snapshot per ogni reportDate distinto (curva Net Worth nel tempo)."""
    data = normalize(sample_xml)
    # la fixture ha 3 reportDate distinti -> 3 snapshot
    assert len(data.snapshots) == 3
    dates = [s.snapshot_date for s in data.snapshots]
    # date distinte
    assert len(set(dates)) == 3
    # ordinate crescenti (deterministico)
    assert dates == sorted(dates)
    # ogni giorno ha il proprio NAV (storia ricostruibile)
    by_date = {s.snapshot_date: s for s in data.snapshots}
    assert by_date[date(2026, 6, 18)].total_assets == Decimal("98100.10")
    assert by_date[date(2026, 6, 19)].total_assets == Decimal("99100.75")
    assert by_date[date(2026, 6, 20)].total_assets == Decimal("99863.75")


def test_balances_only_real_currencies(sample_xml):
    """La riga aggregata BASE_SUMMARY è esclusa; restano EUR e USD."""
    data = normalize(sample_xml)
    balances_by_ccy = {b.currency: b for b in data.balances}
    assert set(balances_by_ccy.keys()) == {"EUR", "USD"}
    # endingCash mappato correttamente
    assert balances_by_ccy["EUR"].balance == Decimal("9230.45")
    assert balances_by_ccy["USD"].balance == Decimal("6500.00")
    # data dal toDate del CashReport (report di periodo)
    assert balances_by_ccy["EUR"].as_of_date == date(2026, 6, 20)


def test_base_summary_excluded_from_balances(sample_xml):
    data = normalize(sample_xml)
    assert all(b.currency != "BASE_SUMMARY" for b in data.balances)


def test_account_id_propagated(sample_xml):
    data = normalize(sample_xml)
    assert all(p.account_id == "U1234567" for p in data.positions)
    assert all(b.account_id == "U1234567" for b in data.balances)
    assert all(s.account_id == "U1234567" for s in data.snapshots)


def test_normalize_rejects_wrong_root():
    """Un FlexStatementResponse (es. errore) NON è uno statement: deve sollevare."""
    err_xml = (
        '<FlexStatementResponse timestamp="x">'
        "<Status>Fail</Status><ErrorCode>1019</ErrorCode>"
        "<ErrorMessage>in progress</ErrorMessage>"
        "</FlexStatementResponse>"
    )
    with pytest.raises(ValueError):
        normalize(err_xml)


# --- Test CashTransaction -> transactions ---

from decimal import Decimal as D  # noqa: E402 — usato solo per questi test

CASH_TX_XML = """<FlexQueryResponse>
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20260101" toDate="20260619">
      <CashTransactions>
        <CashTransaction accountId="U1234567" currency="EUR" fxRateToBase="1"
          amount="5000" type="Deposits &amp; Withdrawals" dateTime="20260115;120000"
          settleDate="20260115" transactionID="111" description="Bonifico in entrata"
          levelOfDetail="DETAIL"/>
        <CashTransaction accountId="U1234567" currency="EUR" fxRateToBase="1"
          amount="-1200" type="Deposits &amp; Withdrawals" dateTime="20260310;120000"
          settleDate="20260310" transactionID="222" description="Prelievo"
          levelOfDetail="DETAIL"/>
        <CashTransaction accountId="U1234567" currency="USD" fxRateToBase="0.9"
          amount="100" type="Dividends" dateTime="20260401;120000"
          transactionID="333" description="DIV" levelOfDetail="DETAIL"/>
      </CashTransactions>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""


def test_normalize_parses_deposits_and_withdrawals():
    data = normalize(CASH_TX_XML)
    # dividendi: il dividendo ORA è incluso (category DIVIDEND); qui si verificano
    # solo i depositi/prelievi (logica esistente, invariata).
    txs = sorted(
        (t for t in data.transactions if t.category in ("deposit", "withdrawal")),
        key=lambda t: t.date,
    )
    assert len(txs) == 2
    assert txs[0].raw_ref == "ibkr:111"
    assert txs[0].amount == D("5000")
    assert txs[0].category == "deposit"
    assert txs[1].category == "withdrawal"
    assert txs[1].amount == D("-1200")


def test_normalize_skips_summary_rows():
    xml = CASH_TX_XML.replace('levelOfDetail="DETAIL"', 'levelOfDetail="SUMMARY"', 1)
    data = normalize(xml)
    # la prima riga (ora SUMMARY) è saltata, resta solo il prelievo DETAIL
    assert all(t.raw_ref != "ibkr:111" for t in data.transactions)


def test_normalize_accepts_real_ibkr_type_string():
    """La stringa di IBKR è "Deposits & Withdrawals".
    CASH_TX_XML è già aggiornata con &amp; nell'XML; dopo il parse di ElementTree
    l'attributo varrà "Deposits & Withdrawals" e il matching per sottostringa lo accetta.
    """
    data = normalize(CASH_TX_XML)
    # la fixture ha 2 depositi/prelievi + 1 dividendo (dividendi: ora catturato)
    assert any(t.category in ("deposit", "withdrawal") for t in data.transactions)
    assert len(data.transactions) == 3
    assert sum(1 for t in data.transactions if t.category in ("deposit", "withdrawal")) == 2


def test_normalize_skips_zero_amount_transaction():
    """Una CashTransaction con amount=0 è patologica e non produce TransactionRow."""
    xml = """<FlexQueryResponse>
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20260101" toDate="20260619">
      <CashTransactions>
        <CashTransaction accountId="U1234567" currency="EUR" fxRateToBase="1"
          amount="0" type="Deposits &amp; Withdrawals" dateTime="20260115;120000"
          settleDate="20260115" transactionID="999" description="Zero patologico"
          levelOfDetail="DETAIL"/>
      </CashTransactions>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""
    data = normalize(xml)
    assert len(data.transactions) == 0
