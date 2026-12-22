"""Test — sezione <Trades> e commissioni «Other Fees» del Flex XML.

Perche' questi test esistono: la sezione `<Trades>` e' l'unica fonte che dice quanto
costa investire. Se il parser la scartasse, lo farebbe in silenzio.

La fixture qui sotto e' SINTETICA (valori inventati) e usa gli attributi del formato Flex:

* la data di regolamento sta in `settleDateTarget` (NON `settleDate`, che esiste
  invece nei `CashTransaction`);
* le conversioni valutarie hanno `assetCategory="CASH"`, i titoli `assetCategory="STK"`;
* `proceeds` e' NEGATIVO sugli acquisti e POSITIVO sulle vendite;
* `ibCommission` e' NEGATIVA (e' un costo);
* `ibCommissionCurrency` puo' differire da `currency` (nelle conversioni EUR.USD
  la commissione e' dichiarata in EUR mentre la riga e' in USD).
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


# Fixture: 1 acquisto ETF in EUR, 1 acquisto in USD, 1 vendita in USD,
# 1 conversione valutaria EUR.USD, 1 titolo con il PUNTO nel simbolo (BRK.B:
# serve a dimostrare che il punto da solo NON identifica una conversione),
# 1 operazione pre-cutoff 2025 (confine), 1 riga aggregata da scartare,
# 1 operazione con commissione in valuta DIVERSA dalla riga (caso senza cambio).
TRADES_XML = """<FlexQueryResponse queryName="example" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20251201" toDate="20260925">
      <!-- la base dichiarata (EUR) qualifica amount_base/fx_rate delle righe -->
      <EquitySummaryInBase>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="EUR" reportDate="20260925" total="1000" cash="0" stock="1000"/>
      </EquitySummaryInBase>
      <Trades>
        <Trade accountId="U1234567" currency="EUR" fxRateToBase="1" assetCategory="STK"
          subCategory="ETF" symbol="VWCE" description="VANGUARD FTSE ALL-WORLD"
          conid="375858281" isin="IE00BK5BQT80" securityID="IE00BK5BQT80"
          securityIDType="ISIN" transactionID="9100000001" tradeID="9000000001" tradeDate="20260210"
          settleDateTarget="20260212" buySell="BUY" quantity="2.5"
          tradePrice="100.25" proceeds="-250.625" ibCommission="-3"
          ibCommissionCurrency="EUR" netCash="-253.625" levelOfDetail="EXECUTION"
          openCloseIndicator="O" transactionType="ExchTrade"/>
        <Trade accountId="U1234567" currency="USD" fxRateToBase="0.8125" assetCategory="STK"
          subCategory="COMMON" symbol="FOOBAR" description="FOOBAR INC"
          conid="900000002" isin="US0000000002" transactionID="9100000002" tradeID="9000000002" tradeDate="20260303"
          settleDateTarget="20260304" buySell="BUY" quantity="1" tradePrice="120"
          proceeds="-120" ibCommission="-1" ibCommissionCurrency="USD"
          netCash="-121" levelOfDetail="EXECUTION" openCloseIndicator="O"
          transactionType="ExchTrade"/>
        <Trade accountId="U1234567" currency="USD" fxRateToBase="0.875" assetCategory="STK"
          subCategory="COMMON" symbol="ACME" description="ACME INC"
          conid="900000001" isin="US0000000001" transactionID="9100000003" tradeID="9000000003" tradeDate="20260505"
          settleDateTarget="20260506" buySell="SELL" quantity="-0.3333" tradePrice="15"
          proceeds="4.9995" ibCommission="-0.049995" ibCommissionCurrency="USD"
          netCash="4.949505" levelOfDetail="EXECUTION" openCloseIndicator="C"
          transactionType="ExchTrade"/>
        <Trade accountId="U1234567" currency="USD" fxRateToBase="0.8" assetCategory="CASH"
          subCategory="" symbol="EUR.USD" description="EUR.USD" conid="12087792" isin=""
          transactionID="9100000004" tradeID="9000000004" tradeDate="20260407" settleDateTarget="20260408"
          buySell="SELL" quantity="-40" tradePrice="1.25" proceeds="50"
          ibCommission="0" ibCommissionCurrency="EUR" netCash="0"
          levelOfDetail="EXECUTION" openCloseIndicator="" transactionType="ExchTrade"/>
        <Trade accountId="U1234567" currency="USD" fxRateToBase="0.86" assetCategory="STK"
          subCategory="COMMON" symbol="BRK.B" description="BERKSHIRE HATHAWAY B"
          conid="11081" isin="US0846707026" transactionID="7600000001" tradeID="1600000001" tradeDate="20260901"
          settleDateTarget="20260903" buySell="BUY" quantity="1" tradePrice="500"
          proceeds="-500" ibCommission="-1" ibCommissionCurrency="USD" netCash="-501"
          levelOfDetail="EXECUTION" openCloseIndicator="O" transactionType="ExchTrade"/>
        <Trade accountId="U1234567" currency="EUR" fxRateToBase="1" assetCategory="STK"
          subCategory="ETF" symbol="VWCE" description="VANGUARD FTSE ALL-WORLD"
          conid="375858281" isin="IE00BK5BQT80" transactionID="4200000000" tradeID="1200000000" tradeDate="20251209"
          settleDateTarget="20251211" buySell="BUY" quantity="2" tradePrice="150"
          proceeds="-300" ibCommission="-3" ibCommissionCurrency="EUR" netCash="-303"
          levelOfDetail="EXECUTION" openCloseIndicator="O" transactionType="ExchTrade"/>
        <Trade accountId="U1234567" currency="EUR" fxRateToBase="1" assetCategory="STK"
          subCategory="ETF" symbol="VWCE" description="VANGUARD FTSE ALL-WORLD"
          conid="375858281" isin="IE00BK5BQT80" tradeID="9000000001" tradeDate="20260210"
          settleDateTarget="20260212" buySell="BUY" quantity="2.5"
          tradePrice="100.25" proceeds="-250.625" ibCommission="-3"
          ibCommissionCurrency="EUR" netCash="-253.625" levelOfDetail="SYMBOL_SUMMARY"
          openCloseIndicator="O" transactionType="ExchTrade"/>
        <Trade accountId="U1234567" currency="USD" fxRateToBase="0.9" assetCategory="STK"
          subCategory="COMMON" symbol="EXMPL" description="EXAMPLE INC" conid="900000003"
          isin="US0000000003" transactionID="7600000002" tradeID="1600000002" tradeDate="20260902"
          settleDateTarget="20260904" buySell="BUY" quantity="1" tradePrice="60"
          proceeds="-60" ibCommission="-1" ibCommissionCurrency="CHF" netCash="-61"
          levelOfDetail="EXECUTION" openCloseIndicator="O" transactionType="ExchTrade"/>
      </Trades>
      <CashTransactions>
        <CashTransaction accountId="U1234567" currency="EUR" fxRateToBase="1"
          description="CASH RECEIPTS / ELECTRONIC FUND TRANSFERS" dateTime="20260202"
          settleDate="20260202" amount="1000" type="Deposits/Withdrawals"
          transactionID="9200000001" reportDate="20260202" levelOfDetail="DETAIL"/>
        <CashTransaction accountId="U1234567" currency="USD" fxRateToBase="0.85"
          assetCategory="STK" subCategory="COMMON" symbol="ACME"
          description="ACME(US0000000001) ADR Fee USD 0.05 PER SHARE - FEE"
          isin="US0000000001" dateTime="20260601;120000" settleDate="20260601"
          amount="-0.5" type="Other Fees" transactionID="9200000002"
          reportDate="20260602" levelOfDetail="DETAIL"/>
        <CashTransaction accountId="U1234567" currency="USD" fxRateToBase="0.88"
          assetCategory="STK" subCategory="COMMON" symbol="FOOBAR"
          description="FOOBAR(US0000000002) CASH DIVIDEND USD 1.50 PER SHARE - FEE"
          isin="US0000000002" dateTime="20260706;120000" settleDate="20260706"
          amount="-0.1" type="Other Fees" transactionID="9200000003"
          reportDate="20260707" levelOfDetail="DETAIL"/>
        <CashTransaction accountId="U1234567" currency="USD" fxRateToBase="0.9"
          assetCategory="STK" symbol="OLD" description="FEE 2025 - FEE"
          dateTime="20251110;120000" settleDate="20251110" amount="-0.5"
          type="Other Fees" transactionID="4000000001" reportDate="20251110"
          levelOfDetail="DETAIL"/>
      </CashTransactions>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""


def _by_trade_id(data):
    return {t.trade_id: t for t in data.trades}


def _by_ref(data):
    return {t.raw_ref: t for t in data.transactions}


# --- Parser delle operazioni --------------------------------------------------

def test_le_operazioni_vengono_estratte_e_non_piu_scartate():
    """Il difetto di partenza: `<Trades>` arrivava e non veniva nemmeno guardata."""
    data = normalize(TRADES_XML)
    trades = _by_trade_id(data)
    # 7 righe EXECUTION distinte (la riga SYMMARY aggregata non conta, vedi test dedicato)
    assert len(trades) == 7
    assert "9000000001" in trades


def test_campi_dell_operazione_su_titolo_in_euro():
    t = _by_trade_id(normalize(TRADES_XML))["9000000001"]
    assert t.symbol == "VWCE"
    assert t.isin == "IE00BK5BQT80"
    assert t.asset_category == "STK"
    assert t.buy_sell == "BUY"
    assert t.trade_date == date(2026, 2, 10)
    # la data di regolamento sta in settleDateTarget: formato Flex
    assert t.settle_date == date(2026, 2, 12)
    assert t.quantity == Decimal("2.5")
    assert t.trade_price == Decimal("100.25")
    assert t.currency == "EUR"
    assert t.is_fx_conversion is False


def test_i_segni_sono_quelli_di_ibkr_non_riscritti():
    """Conservare i segni della fonte rende una SOMMA di `commission` direttamente
    il costo, col segno giusto, senza che chi legge debba ricordare una convenzione
    nostra. Acquisto: proceeds < 0. Commissione: sempre < 0 (e' un costo)."""
    trades = _by_trade_id(normalize(TRADES_XML))
    acquisto = trades["9000000001"]
    assert acquisto.proceeds == Decimal("-250.625")
    assert acquisto.commission == Decimal("-3")
    assert acquisto.commission_currency == "EUR"

    vendita = trades["9000000003"]
    assert vendita.buy_sell == "SELL"
    assert vendita.proceeds == Decimal("4.9995")   # incasso: positivo
    assert vendita.quantity == Decimal("-0.3333")    # quantita' negativa in uscita
    assert vendita.commission == Decimal("-0.049995")


def test_conversione_in_euro_con_fxratetobase_di_ibkr():
    """Convenzione IBKR (`amount * fxRateToBase`), NON quella BCE
    (`amount / rate_to_eur`): sono in conflitto. Per le
    operazioni la fonte del dato E' IBKR, quindi si usa il cambio che IBKR
    dichiara sulla riga stessa."""
    t = _by_trade_id(normalize(TRADES_XML))["9000000002"]
    assert t.fx_rate == Decimal("0.8125")
    assert t.proceeds_base == Decimal("-120") * Decimal("0.8125")
    assert t.commission_base == Decimal("-1") * Decimal("0.8125")


def test_commissione_in_valuta_senza_cambio_resta_non_convertita():
    """`ibCommissionCurrency` diverso da `currency` e commissione non nulla: il
    cambio di QUELLA valuta non e' sulla riga. Non si inventa: commission_base
    resta None e chi aggrega deve escluderla e contarla."""
    t = _by_trade_id(normalize(TRADES_XML))["1600000002"]
    assert t.commission == Decimal("-1")
    assert t.commission_currency == "CHF"
    assert t.commission_base is None
    # il controvalore dell'operazione invece si converte (e' in `currency`)
    assert t.proceeds_base == Decimal("-60") * Decimal("0.9")


# --- Conversioni valutarie ----------------------------------------------------

def test_la_conversione_valutaria_e_riconosciuta_da_assetcategory():
    """Nel formato Flex le righe EUR.USD hanno assetCategory="CASH",
    le righe su titoli hanno "STK". Non sono acquisti: non vanno contate ne'
    come investimento ne' come costo."""
    t = _by_trade_id(normalize(TRADES_XML))["9000000004"]
    assert t.is_fx_conversion is True
    assert t.symbol == "EUR.USD"
    assert t.asset_category == "CASH"
    assert t.commission == Decimal("0")


def test_il_punto_nel_simbolo_da_solo_non_fa_una_conversione():
    """BRK.B e' un'azione con il punto nel ticker. Se il criterio fosse il punto,
    un acquisto vero finirebbe fra le conversioni e SPARIREBBE dal conto dei costi:
    il criterio autorevole e' `assetCategory`."""
    t = _by_trade_id(normalize(TRADES_XML))["1600000001"]
    assert t.is_fx_conversion is False
    assert t.commission == Decimal("-1")


# --- Righe da scartare --------------------------------------------------------

def test_le_righe_aggregate_non_producono_operazioni():
    """Se la query Flex includesse i riepiloghi per simbolo, sommarli alle
    esecuzioni raddoppierebbe commissioni e investito. La riga SYMBOL_SUMMARY ha
    lo STESSO tradeID dell'esecuzione: qui si verifica che non passi due volte."""
    data = normalize(TRADES_XML)
    assert [t.trade_id for t in data.trades].count("9000000001") == 1
    assert all(t.level_of_detail != "SYMBOL_SUMMARY" for t in data.trades)


def test_operazione_senza_tradeid_scartata():
    """Senza tradeID l'idempotenza e' impossibile: meglio perdere la riga che
    duplicarla a ogni import."""
    xml = TRADES_XML.replace('tradeID="9000000002"', 'tradeID=""')
    assert "9000000002" not in _by_trade_id(normalize(xml))


# --- Confine di immutabilita' (guard) ---------------------------------

def test_il_path_live_scarta_le_operazioni_pre_cutoff():
    """Lo storico pre-2026 e' competenza ESCLUSIVA del backfill. Senza
    questo filtro il job notturno riscriverebbe il blocco dichiarato immutabile."""
    trades = _by_trade_id(normalize_for_live(TRADES_XML))
    assert "1200000000" not in trades   # 2025-12-09: fuori
    assert "9000000001" in trades       # 2026-02-10: dentro


def test_il_backfill_scarta_le_operazioni_post_cutoff(tmp_path):
    p = tmp_path / "flex.xml"
    p.write_text(TRADES_XML, encoding="utf-8")
    trades = _by_trade_id(prepare_backfill([p]))
    assert "1200000000" in trades       # 2025-12-09: dentro
    assert "9000000001" not in trades   # 2026-02-10: fuori


# --- «Other Fees» -------------------------------------------------------------

def test_le_other_fees_diventano_movimenti_fee_broker():
    """Erano scartate: `normalize()` riconosceva solo Deposits/Withdrawals e i
    dividendi. Sono fee ADR e su dividendi: costi reali, gia' dentro il NAV ma
    invisibili."""
    txs = _by_ref(normalize(TRADES_XML))
    fee = txs["ibkr:9200000002"]
    assert fee.category == "FEE_BROKER"
    assert fee.amount == Decimal("-0.5")       # segno della fonte: e' un costo
    assert fee.currency == "USD"
    assert fee.amount_base == Decimal("-0.5") * Decimal("0.85")
    assert fee.symbol == "ACME"                  # il titolo che l'ha generata
    assert fee.date == date(2026, 6, 1)


def test_il_deposito_e_i_dividendi_restano_come_prima():
    """Non-regressione: aggiungere una categoria non deve spostare le esistenti."""
    txs = _by_ref(normalize(TRADES_XML))
    assert txs["ibkr:9200000001"].category == "deposit"
    assert txs["ibkr:9200000001"].amount == Decimal("1000")


def test_le_fee_pre_cutoff_seguono_lo_stesso_confine():
    txs = _by_ref(normalize_for_live(TRADES_XML))
    assert "ibkr:4000000001" not in txs   # fee 2025-11-10: fuori dal path live


# --- Scrittura idempotente ----------------------------------------------------

@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def test_le_operazioni_si_scrivono_su_db(conn):
    data = normalize(TRADES_XML)
    counts = write_normalized(conn, data, dialect=DIALECT_SQLITE)
    assert counts["trades"] == 7
    row = conn.execute(
        "SELECT symbol, buy_sell, proceeds, commission, commission_currency, "
        "proceeds_base, commission_base, is_fx_conversion, settle_date, isin "
        "FROM trades WHERE trade_id = '9000000001'"
    ).fetchone()
    assert row[0] == "VWCE"
    assert row[1] == "BUY"
    assert float(row[2]) == pytest.approx(-250.625)
    assert float(row[3]) == pytest.approx(-3.0)
    assert row[4] == "EUR"
    assert float(row[5]) == pytest.approx(-250.625)
    assert float(row[6]) == pytest.approx(-3.0)
    assert row[7] in (0, False)
    assert row[8] == "2026-02-12"
    assert row[9] == "IE00BK5BQT80"


def test_reimportare_non_duplica_le_operazioni(conn):
    """Idempotenza su trade_id: il job notturno riporta lo stesso XML ogni notte
    (l'export e' YearToDate), quindi la seconda passata DEVE essere un UPDATE."""
    data = normalize(TRADES_XML)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    assert conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 7


def test_reimportare_aggiorna_i_valori_corretti(conn):
    """Se IBKR ricalcola una riga (es. commissione rettificata), l'upsert la
    aggiorna in place invece di lasciare il vecchio valore accanto al nuovo."""
    write_normalized(conn, normalize(TRADES_XML), dialect=DIALECT_SQLITE)
    corretto = TRADES_XML.replace('ibCommission="-3"', 'ibCommission="-2.5"', 1)
    write_normalized(conn, normalize(corretto), dialect=DIALECT_SQLITE)
    val = conn.execute(
        "SELECT commission FROM trades WHERE trade_id = '9000000001'"
    ).fetchone()[0]
    assert float(val) == pytest.approx(-2.5)
    assert conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 7


def test_le_fee_si_scrivono_idempotenti(conn):
    c1 = write_normalized(conn, normalize(TRADES_XML), dialect=DIALECT_SQLITE)
    c2 = write_normalized(conn, normalize(TRADES_XML), dialect=DIALECT_SQLITE)
    assert c1["transactions"] == c2["transactions"] == 4
    n = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE category = 'FEE_BROKER'"
    ).fetchone()[0]
    assert n == 3


# --- BLINDATURA: le fee NON devono entrare in versato_netto -------------------

def test_le_fee_non_entrano_nei_flussi_di_capitale(conn):
    """Errore silenzioso da prevenire: `versato_netto` filtra
    `category IN ('deposit','withdrawal')`. Una fee NON e' un versamento: se un
    giorno finisse in quel filtro, erroderebbe `guadagno` della stessa cifra
    (guadagno = nav - nav_start - versato) e falserebbe TWR/XIRR **senza un solo
    errore a schermo**. Qui si chiama la funzione VERA dell'API, non una copia."""
    from api.queries import _carica_transazioni

    write_normalized(conn, normalize(TRADES_XML), dialect=DIALECT_SQLITE)
    flussi = _carica_transazioni(conn)
    # solo il deposito di 1000 EUR: ne' le 3 fee ne' altro
    assert flussi == [(date(2026, 2, 2), 1000.0)]
