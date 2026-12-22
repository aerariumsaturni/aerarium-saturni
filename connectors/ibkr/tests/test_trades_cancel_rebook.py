"""Test — operazioni CANCELLATE e RI-REGISTRATE da IBKR, e commissioni in valuta BASE.

Due difetti possibili, entrambi silenziosi: la somma delle commissioni in DB non torna
con quella che IBKR dichiara nel proprio CashReport.

1. **Cancellazione + ri-registrazione.** IBKR può annullare e ri-registrare
   un'esecuzione. Nell'export la stessa operazione compare allora TRE volte:
   - l'originale (`ExchTrade`, commissione −2, `netCash` −202);
   - la cancellazione (`TradeCancel`, `tradeID` VUOTO, `origTradeID` = l'originale,
     quantità e controvalore di segno opposto, commissione 0: restituisce SOLO il
     controvalore, `netCash` +200);
   - la ri-registrazione (`ExchTrade`, STESSO `tradeID` dell'originale, commissione 0).
   La cassa di IBKR conta la commissione da −2 (la cancellazione non la restituisce).
   Un parser che tenesse una riga per `tradeID` («l'ultima vince») e buttasse le
   righe senza `tradeID` conserverebbe la ri-registrazione a 0 € e perderebbe i −2 €.

   Modello scelto: **una riga per RIGA di IBKR**, chiave `transactionID` (unico per
   riga, presente anche sulla cancellazione). Le tre righe coi loro segni SOMMANO
   esattamente a ciò che è successo: quantità +1,25, controvalore −200,
   commissione −2. `trade_id` resta l'identificatore dell'OPERAZIONE (sulla
   cancellazione = `origTradeID`), così chi aggrega per operazione la conta una volta.

2. **Commissione in valuta base su una riga in altra valuta.** Le conversioni
   EUR.CHF/CHF.USD possono avere `currency` CHF/USD ma `ibCommissionCurrency="EUR"`: il
   cambio di quella valuta non è sulla riga, ma se la commissione È nella valuta base
   del conto il cambio non serve: vale 1.
   La valuta base NON si cabla: la dichiara IBKR (`EquitySummaryByReportDateInBase
   @currency`). Se l'export non la dichiara, resta NULL.

Fixture SINTETICA: struttura e attributi del formato Flex, valori inventati.
"""

from __future__ import annotations

import sqlite3
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.ibkr.db import DIALECT_SQLITE, write_normalized
from connectors.ibkr.normalize import normalize

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"
sqlite3.register_adapter(Decimal, str)

_VWCE = ('accountId="U1234567" currency="EUR" fxRateToBase="1" assetCategory="STK" '
         'subCategory="ETF" symbol="VWCE" description="VANGUARD FTSE ALL-WORLD" '
         'conid="375858281" isin="IE00BK5BQT80" tradeDate="20250310" '
         'settleDateTarget="20250312" levelOfDetail="EXECUTION" ibOrderID="9300000001"')

XML = f"""<FlexQueryResponse queryName="example" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20250101" toDate="20251231">
      <EquitySummaryInBase>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="EUR"
          reportDate="20251231" cash="100" stock="200" total="300"/>
      </EquitySummaryInBase>
      <CashReport>
        <CashReportCurrency accountId="U1234567" currency="BASE_SUMMARY"
          levelOfDetail="BaseCurrency" fromDate="20250101" toDate="20251231"
          commissions="-5" endingCash="100"/>
      </CashReport>
      <OpenPositions>
        <OpenPosition accountId="U1234567" symbol="VWCE" conid="375858281"
          assetCategory="STK" currency="EUR" position="1.25" positionValue="200"
          fxRateToBase="1" reportDate="20251231"/>
      </OpenPositions>
      <Trades>
        <Trade {_VWCE} transactionType="ExchTrade" tradeID="9000000001"
          transactionID="9100000001" origTradeID="" exchange="IBRECINV" buySell="BUY"
          quantity="1.25" tradePrice="160" proceeds="-200" netCash="-202"
          ibCommission="-2" ibCommissionCurrency="EUR" notes="RI"/>
        <Trade {_VWCE} transactionType="TradeCancel" tradeID=""
          transactionID="9100000002" origTradeID="9000000001" exchange="--"
          buySell="BUY (Ca.)" quantity="-1.25" tradePrice="160" proceeds="200"
          netCash="200" ibCommission="0" ibCommissionCurrency="EUR" notes="Ca"/>
        <Trade {_VWCE} transactionType="ExchTrade" tradeID="9000000001"
          transactionID="9100000003" origTradeID="" exchange="IBRECINV" buySell="BUY"
          quantity="1.25" tradePrice="160" proceeds="-200" netCash="-200"
          ibCommission="0" ibCommissionCurrency="EUR" notes="RI"/>
        <Trade accountId="U1234567" currency="CHF" fxRateToBase="1.05"
          assetCategory="CASH" symbol="EUR.CHF" description="EUR.CHF" conid="12087802"
          tradeDate="20250203" settleDateTarget="20250205" levelOfDetail="EXECUTION"
          transactionType="ExchTrade" tradeID="9000000002" transactionID="9100000004"
          exchange="IDEALFX" buySell="BUY" quantity="1000" tradePrice="0.95"
          proceeds="-950" netCash="0" ibCommission="-1.5"
          ibCommissionCurrency="EUR"/>
        <Trade accountId="U1234567" currency="USD" fxRateToBase="0.9"
          assetCategory="CASH" symbol="CHF.USD" description="CHF.USD" conid="12087817"
          tradeDate="20250203" settleDateTarget="20250205" levelOfDetail="EXECUTION"
          transactionType="ExchTrade" tradeID="9000000003" transactionID="9100000005"
          exchange="IDEALFX" buySell="SELL" quantity="-100" tradePrice="1.1"
          proceeds="110" netCash="0" ibCommission="-1.5"
          ibCommissionCurrency="GBP"/>
      </Trades>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""


def _per_tx(data):
    return {t.transaction_id: t for t in data.trades}


# --- 1. Cancellazione e ri-registrazione: il parser ---------------------------

def test_le_tre_righe_di_ibkr_sono_tutte_conservate():
    """Nessuna riga di esecuzione si perde: nemmeno la cancellazione senza tradeID."""
    righe = [t for t in normalize(XML).trades if t.symbol == "VWCE"]
    assert sorted(t.transaction_id for t in righe) == [
        "9100000001", "9100000002", "9100000003"]


def test_la_cancellazione_e_marcata_e_agganciata_all_operazione_originale():
    canc = _per_tx(normalize(XML))["9100000002"]
    assert canc.transaction_type == "TradeCancel"
    # tradeID è vuoto sulla riga: l'operazione si identifica con origTradeID
    assert canc.trade_id == "9000000001"
    assert canc.quantity == Decimal("-1.25")
    assert canc.proceeds == Decimal("200")
    assert canc.commission == Decimal("0")
    assert canc.exchange == "--"   # come la dà IBKR, non riscritto


def test_originale_e_ri_registrazione_restano_due_righe_distinte():
    t = _per_tx(normalize(XML))
    assert t["9100000001"].transaction_type == "ExchTrade"
    assert t["9100000001"].commission == Decimal("-2")
    assert t["9100000003"].commission == Decimal("0")
    assert t["9100000001"].trade_id == t["9100000003"].trade_id == "9000000001"


def test_la_somma_delle_tre_righe_e_quello_che_e_successo_davvero():
    """Il criterio che rende la rappresentazione corretta: sommate coi segni di
    IBKR, le tre righe danno UNA quota comprata, UN controvalore pagato e la
    commissione che la cassa di IBKR ha davvero addebitato."""
    righe = [t for t in normalize(XML).trades if t.symbol == "VWCE"]
    assert sum(t.quantity for t in righe) == Decimal("1.25")
    assert sum(t.proceeds for t in righe) == Decimal("-200")
    assert sum(t.commission_base for t in righe) == Decimal("-2")


def test_riga_senza_transaction_id_scartata():
    """Senza transactionID l'idempotenza è impossibile: meglio perdere la riga
    (con un avviso nel log) che duplicarla a ogni import."""
    xml = XML.replace('transactionID="9100000003"', 'transactionID=""')
    assert "9100000003" not in _per_tx(normalize(xml))
    assert len([t for t in normalize(xml).trades if t.symbol == "VWCE"]) == 2


def test_cancellazione_senza_origtradeid_scartata():
    """Una cancellazione che non dice COSA cancella non si può agganciare a
    nessuna operazione: non si inventa l'aggancio."""
    xml = XML.replace('origTradeID="9000000001"', 'origTradeID=""')
    assert "9100000002" not in _per_tx(normalize(xml))


# --- 2. Commissione in valuta base -------------------------------------------

def test_commissione_nella_valuta_base_non_richiede_cambio():
    """EUR.CHF: riga in CHF, commissione in EUR = valuta base → vale 1:1."""
    t = _per_tx(normalize(XML))["9100000004"]
    assert t.commission_currency == "EUR"
    assert t.commission_base == Decimal("-1.5")


def test_commissione_in_una_terza_valuta_resta_non_convertita():
    """Né la valuta della riga (USD) né la base (EUR): il cambio non c'è."""
    t = _per_tx(normalize(XML))["9100000005"]
    assert t.commission_base is None


def test_senza_valuta_base_dichiarata_non_si_assume_l_euro():
    """Se l'export non dichiara la valuta base, non la si cabla."""
    import re
    xml = re.sub(r"<EquitySummaryInBase>.*?</EquitySummaryInBase>", "", XML, flags=re.S)
    assert _per_tx(normalize(xml))["9100000004"].commission_base is None


# --- Scrittura: idempotenza e righe legacy ------------------------------------

@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def test_si_scrivono_tutte_e_tre_le_righe_e_la_riesecuzione_non_duplica(conn):
    for _ in range(3):
        write_normalized(conn, normalize(XML), dialect=DIALECT_SQLITE)
    n, somma = conn.execute(
        "SELECT COUNT(*), SUM(commission_base) FROM trades WHERE symbol = 'VWCE'"
    ).fetchone()
    assert n == 3
    assert float(somma) == pytest.approx(-2.0)
    assert conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 5


def test_le_righe_legacy_senza_transaction_id_vengono_sostituite(conn):
    """Prima della migrazione 008: righe scritte con la vecchia
    chiave (una per tradeID, transaction_id NULL). Reimportare lo stesso XML
    deve SOSTITUIRLE, non affiancarle: altrimenti ogni operazione conterebbe doppio."""
    conn.execute(
        "INSERT INTO accounts (source, name, type) VALUES ('ibkr', 'U1234567', 'broker')")
    conn.execute(
        "INSERT INTO trades (account_id, trade_id, trade_date, symbol, currency, "
        "quantity, proceeds, commission, commission_base, proceeds_base) "
        "VALUES (1, '9000000001', '2025-03-10', 'VWCE', 'EUR', 1.25, -200, 0, 0, -200)")
    # una riga legacy di un'operazione che NON è nell'XML: non va toccata
    conn.execute(
        "INSERT INTO trades (account_id, trade_id, trade_date, symbol, currency) "
        "VALUES (1, '999', '2025-01-02', 'ALTRO', 'EUR')")
    conn.commit()
    write_normalized(conn, normalize(XML), dialect=DIALECT_SQLITE)
    righe = conn.execute(
        "SELECT transaction_id FROM trades WHERE trade_id = '9000000001' "
        "ORDER BY transaction_id").fetchall()
    assert [r[0] for r in righe] == ["9100000001", "9100000002", "9100000003"]
    assert conn.execute(
        "SELECT COUNT(*) FROM trades WHERE trade_id = '999'").fetchone()[0] == 1


# --- Quadratura con i totali dichiarati da IBKR --------------------------------
# Nella fixture principale una commissione è in GBP e resta fuori dalla somma: qui la
# si riporta in EUR (= base), così ogni riga è convertibile e la somma DEVE chiudere.

XML_QUADRATO = XML.replace('ibCommissionCurrency="GBP"', 'ibCommissionCurrency="EUR"')


def test_le_commissioni_tornano_con_quelle_del_cash_report():
    """La somma di `commission_base` è il totale `commissions` che l'export dichiara
    in CashReport BASE_SUMMARY: −2 dell'acquisto ri-registrato, −1,50 per ciascun cambio."""
    [dichiarato] = [Decimal(c.get("commissions"))
                    for c in ET.fromstring(XML_QUADRATO).iter("CashReportCurrency")
                    if c.get("currency") == "BASE_SUMMARY"]
    trades = normalize(XML_QUADRATO).trades
    assert all(t.commission_base is not None for t in trades)
    assert sum(t.commission_base for t in trades) == dichiarato == Decimal("-5")


def test_le_quote_tornano_con_le_posizioni_dichiarate():
    """Nessuna quantità contata due volte: la somma delle esecuzioni è la posizione
    che IBKR dichiara in OpenPositions."""
    data = normalize(XML_QUADRATO)
    quote = sum(t.quantity for t in data.trades if t.symbol == "VWCE")
    [pos] = [p.quantity for p in data.positions if p.symbol == "VWCE"]
    assert quote == pos == Decimal("1.25")
