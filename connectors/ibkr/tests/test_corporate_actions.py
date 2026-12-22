"""Test — AZIONI SOCIETARIE (sezione <CorporateActions> del Flex).

Perché esistono: un raggruppamento azionario non sta fra le operazioni ma
in una sezione a parte, con DUE righe `type="RS"` dello stesso `actionID`. Esempio
inventato, ACME raggruppa 1:30 una posizione di 400 azioni:
  - il titolo VECCHIO (`ACME.OLD`, conid/ISIN vecchi) esce: −400;
  - il titolo NUOVO   (`ACME`,     conid/ISIN nuovi) entra: +13,3333.
Poi la frazione 0,3333 è venduta come operazione normale (`Trade`, già in `trades`).
Senza la sezione, sommando le operazioni si ottengono 399,6667 azioni invece di 13.

Modello scelto: tabella DEDICATA `corporate_actions` (migrazione 009), chiave
d'idempotenza `transaction_id`. NON righe in `trades`: `/api/costi` e il cancello di
cassa contano operazioni e volumi per `trade_id`, e un'azione societaria non è
un'operazione (niente commissione, niente controvalore).
La ricostruzione delle quantità si fa PER CONID (il simbolo cambia: ACME.OLD/ACME).

Fixture sintetica: attributi del formato Flex, valori e numero di conto inventati.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.ibkr.cutoff import filter_by_cutoff
from connectors.ibkr.db import DIALECT_SQLITE, write_normalized
from connectors.ibkr.normalize import normalize

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"
sqlite3.register_adapter(Decimal, str)

_CA_COMUNI = ('accountId="U1234567" acctAlias="" model="" currency="USD" fxRateToBase="0.875" '
              'assetCategory="STK" subCategory="COMMON" issuerCountryCode="US" multiplier="1" '
              'reportDate="20260505" dateTime="20260504;120000" amount="0" proceeds="0" value="0" '
              'costBasis="" fifoPnlRealized="0" mtmPnl="0" code="" type="RS" actionID="9400000001" '
              'levelOfDetail="DETAIL"')
_DESCR = "ACME(US0000000001) SPLIT 1 FOR 30"

CA_NUOVO = (f'<CorporateAction {_CA_COMUNI} symbol="ACME" conid="900000002" '
            f'isin="US0000000019" securityID="US0000000019" securityIDType="ISIN" '
            f'description="{_DESCR} (ACME, ACME INC, US0000000019)" '
            f'actionDescription="{_DESCR}" quantity="13.3333" transactionID="9500000002" />')
CA_VECCHIO = (f'<CorporateAction {_CA_COMUNI} symbol="ACME.OLD" conid="900000001" '
              f'isin="US0000000001" securityID="US0000000001" securityIDType="ISIN" '
              f'description="{_DESCR} (ACME.OLD, ACME INC, US0000000001)" '
              f'actionDescription="{_DESCR}" quantity="-400" transactionID="9500000001" />')

_TRADE = ('accountId="U1234567" currency="USD" fxRateToBase="0.85" assetCategory="STK" '
          'subCategory="COMMON" levelOfDetail="EXECUTION" transactionType="ExchTrade" '
          'ibCommissionCurrency="USD" description="ACME INC"')


def _xml(corporate_actions: str | None, *, trades: str = "", posizioni: str = "",
         from_date: str = "20250101") -> str:
    sezione = "" if corporate_actions is None else f"<CorporateActions>{corporate_actions}</CorporateActions>"
    return f"""<FlexQueryResponse queryName="example" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="{from_date}" toDate="20260630">
      <EquitySummaryInBase>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="EUR"
          reportDate="20260630" cash="10" stock="100" total="110"/>
      </EquitySummaryInBase>
      <OpenPositions>{posizioni}</OpenPositions>
      <Trades>{trades}</Trades>
      {sezione}
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""


# storia inventata: acquisti e vendite prima di un raggruppamento (conid vecchio),
# raggruppamento, frazione venduta lo stesso giorno (conid nuovo)
TRADES_ACME = "".join([
    f'<Trade {_TRADE} symbol="ACME" conid="900000001" isin="US0000000001" tradeDate="20250303" '
    f'tradeID="1" transactionID="11" buySell="BUY" quantity="700" tradePrice="1" proceeds="-700" ibCommission="-1"/>',
    f'<Trade {_TRADE} symbol="ACME" conid="900000001" isin="US0000000001" tradeDate="20250410" '
    f'tradeID="2" transactionID="12" buySell="SELL" quantity="-300" tradePrice="1" proceeds="300" ibCommission="-1"/>',
    f'<Trade {_TRADE} symbol="ACME" conid="900000002" isin="US0000000019" tradeDate="20260505" '
    f'tradeID="3" transactionID="13" buySell="SELL" quantity="-0.3333" tradePrice="15" '
    f'proceeds="4.9995" ibCommission="-0.049995" notes="LF"/>',
])
POSIZIONE_ACME = ('<OpenPosition accountId="U1234567" symbol="ACME" conid="900000002" '
                  'isin="US0000000019" assetCategory="STK" currency="USD" position="13" '
                  'reportDate="20260630" positionValue="195" fxRateToBase="0.85"/>')


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


# --- parsing ------------------------------------------------------------------------

def test_le_due_righe_del_raggruppamento_sono_lette():
    data = normalize(_xml(CA_NUOVO + CA_VECCHIO))
    per_simbolo = {r.symbol: r for r in data.corporate_actions}
    assert set(per_simbolo) == {"ACME", "ACME.OLD"}
    nuovo, vecchio = per_simbolo["ACME"], per_simbolo["ACME.OLD"]
    assert (nuovo.quantity, vecchio.quantity) == (Decimal("13.3333"), Decimal("-400"))
    assert (nuovo.conid, vecchio.conid) == ("900000002", "900000001")
    assert (nuovo.isin, vecchio.isin) == ("US0000000019", "US0000000001")
    assert nuovo.action_type == "RS"
    assert nuovo.action_id == vecchio.action_id == "9400000001"
    assert nuovo.transaction_id == "9500000002"
    assert nuovo.report_date == date(2026, 5, 5)
    assert nuovo.action_date == date(2026, 5, 4)      # da dateTime
    assert nuovo.currency == "USD"
    assert nuovo.fx_rate == Decimal("0.875")
    assert nuovo.proceeds == Decimal("0") and nuovo.value == Decimal("0")
    assert "SPLIT 1 FOR 30" in nuovo.description


def test_sezione_assente_o_vuota_non_rompe_nulla():
    assert normalize(_xml(None)).corporate_actions == []
    assert normalize(_xml("")).corporate_actions == []


def test_riga_senza_transaction_id_scartata_con_warning(caplog):
    riga = CA_NUOVO.replace('transactionID="9500000002"', 'transactionID=""')
    with caplog.at_level(logging.WARNING, logger="connectors.ibkr.normalize"):
        data = normalize(_xml(riga + CA_VECCHIO))
    assert [r.symbol for r in data.corporate_actions] == ["ACME.OLD"]
    assert "CorporateAction scartata" in caplog.text


def test_righe_di_riepilogo_ignorate_se_ci_sono_le_righe_di_dettaglio():
    riepilogo = CA_NUOVO.replace('levelOfDetail="DETAIL"', 'levelOfDetail="SUMMARY"').replace(
        'transactionID="9500000002"', 'transactionID="999"')
    data = normalize(_xml(CA_NUOVO + CA_VECCHIO + riepilogo))
    assert sorted(r.transaction_id for r in data.corporate_actions) == ["9500000001", "9500000002"]


def test_tipo_sconosciuto_conservato_non_ignorato():
    altro = CA_NUOVO.replace('type="RS"', 'type="XX"')
    [r] = normalize(_xml(altro)).corporate_actions
    assert r.action_type == "XX"


# --- confine di immutabilita' ---------------------------------------------------------------------

def test_cutoff_divide_le_azioni_societarie_come_il_resto():
    vecchia = CA_VECCHIO.replace('reportDate="20260505"', 'reportDate="20251201"').replace(
        'transactionID="9500000001"', 'transactionID="555"')
    data = normalize(_xml(CA_NUOVO + vecchia))
    live = filter_by_cutoff(data, historical=False)
    storico = filter_by_cutoff(data, historical=True)
    assert [r.transaction_id for r in live.corporate_actions] == ["9500000002"]
    assert [r.transaction_id for r in storico.corporate_actions] == ["555"]


# --- scrittura ---------------------------------------------------------------------------

def _conta(conn, tabella):
    return conn.execute(f"SELECT COUNT(*) FROM {tabella}").fetchone()[0]


def test_scrittura_idempotente_e_trades_non_toccata(conn):
    data = normalize(_xml(CA_NUOVO + CA_VECCHIO, trades=TRADES_ACME))
    c1 = write_normalized(conn, data, dialect=DIALECT_SQLITE)
    assert c1["corporate_actions"] == 2
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    assert _conta(conn, "corporate_actions") == 2
    # le azioni societarie NON finiscono fra le operazioni (costi e conteggi per trade_id intatti)
    assert _conta(conn, "trades") == 3
    riga = conn.execute(
        "SELECT action_type, action_id, report_date, symbol, conid, quantity, currency "
        "FROM corporate_actions WHERE transaction_id = '9500000002'").fetchone()
    assert riga[:5] == ("RS", "9400000001", "2026-05-05", "ACME", "900000002")
    assert Decimal(str(riga[5])) == Decimal("13.3333")


def test_ricostruzione_quantita_per_conid_torna_alla_posizione(conn):
    data = normalize(_xml(CA_NUOVO + CA_VECCHIO, trades=TRADES_ACME, posizioni=POSIZIONE_ACME))
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    # la query che verifica le quantita' sul registro
    righe = conn.execute("""
        SELECT conid, SUM(q) FROM (
            SELECT conid, quantity AS q FROM trades WHERE trade_date <= '2026-06-30'
            UNION ALL
            SELECT conid, quantity FROM corporate_actions WHERE report_date <= '2026-06-30'
        ) GROUP BY conid ORDER BY conid""").fetchall()
    per_conid = {c: Decimal(str(q)) for c, q in righe}
    assert per_conid["900000001"] == 0               # il titolo vecchio è uscito tutto
    assert per_conid["900000002"] == Decimal("13")   # = OpenPositions
    [(pos,)] = conn.execute("SELECT quantity FROM positions WHERE conid = '900000002'").fetchall()
    assert Decimal(str(pos)) == per_conid["900000002"]
    # senza le azioni societarie la somma per SIMBOLO dava il numero sbagliato
    [(solo_trades,)] = conn.execute(
        "SELECT SUM(quantity) FROM trades WHERE symbol = 'ACME'").fetchall()
    assert Decimal(str(solo_trades)) == Decimal("399.6667")
