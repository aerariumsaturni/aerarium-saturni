"""Valuta base PER RIGA nel connettore IBKR.

Ogni riga scritta dichiara la valuta di `*_base`/`fx_rate`: quella che l'export
DICHIARA (`EquitySummaryByReportDateInBase@currency`), letta una volta per statement
e copiata su ogni riga, mai cablata. I saldi fanno eccezione: IBKR non li converte,
quindi base = valuta del saldo ((a)). Il guard di
coerenza è provato in test_export_coherence.py.

Fixture sintetica (numero di conto finto, importi inventati).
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

_TABELLE_BASE = ("positions", "balances", "transactions", "trades", "corporate_actions")
# tabelle che portano la base DICHIARATA dall'export (i saldi no: base = nativa)
_TABELLE_BASE_DICH = ("positions", "transactions", "trades", "corporate_actions")


def _xml(base: str | None, *, fx_sulle_azioni: bool = True) -> str:
    """Export con tutte le sezioni; `base=None` = nessuna sezione «in base»."""
    summary = "" if base is None else f"""
      <EquitySummaryInBase>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="{base}"
          reportDate="20260108" cash="10" stock="90" total="100"/>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="{base}"
          reportDate="20260109" cash="10" stock="91" total="101"/>
      </EquitySummaryInBase>"""
    fx_ca = 'fxRateToBase="0.9"' if fx_sulle_azioni else ""
    return f"""<FlexQueryResponse queryName="q" type="AF">
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20260101" toDate="20260109">{summary}
      <OpenPositions>
        <OpenPosition accountId="U1234567" symbol="VWCE" assetCategory="STK" currency="EUR"
          position="2" positionValue="200" fxRateToBase="1" reportDate="20260109"/>
      </OpenPositions>
      <CashReport>
        <CashReportCurrency accountId="U1234567" currency="USD" levelOfDetail="Currency"
          fromDate="20260101" toDate="20260109" endingCash="5"/>
      </CashReport>
      <CashTransactions>
        <CashTransaction accountId="U1234567" currency="EUR" fxRateToBase="1"
          amount="300" type="Deposits &amp; Withdrawals" dateTime="20260105;120000"
          settleDate="20260105" transactionID="9001" description="Bonifico"
          levelOfDetail="DETAIL"/>
      </CashTransactions>
      <Trades>
        <Trade accountId="U1234567" currency="EUR" fxRateToBase="1" assetCategory="STK"
          symbol="VWCE" tradeDate="20260106" tradeID="77" transactionID="9002"
          buySell="BUY" quantity="2" tradePrice="100" proceeds="-200" ibCommission="-1"
          ibCommissionCurrency="EUR" levelOfDetail="EXECUTION" transactionType="ExchTrade"/>
      </Trades>
      <CorporateActions>
        <CorporateAction accountId="U1234567" currency="USD" {fx_ca} type="RS"
          symbol="XYZ" conid="1" reportDate="20260107" quantity="1" transactionID="9003"
          levelOfDetail="DETAIL"/>
      </CorporateActions>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _basi(conn, tabella: str) -> list[str]:
    return [r[0] for r in conn.execute(f"SELECT base_currency FROM {tabella} ORDER BY id")]


def test_normalize_copia_la_base_dichiarata_su_ogni_riga():
    data = normalize(_xml("CHF"))
    righe = data.positions + data.transactions + data.trades + data.corporate_actions
    assert len(righe) == 4
    assert {r.base_currency for r in righe} == {"CHF"}
    # saldo USD: base = la sua valuta, non quella dell'export ((a))
    assert [b.base_currency for b in data.balances] == ["USD"]
    assert {s.currency_ref for s in data.snapshots} == {"CHF"}


@pytest.mark.parametrize("base", ["EUR", "CHF"])
def test_le_righe_scritte_portano_la_base_dell_export(conn, base):
    """La base scritta e' quella dell'export (CHF incluso), non un default ne' una
    costante 'EUR'; il saldo USD porta la propria valuta."""
    write_normalized(conn, normalize(_xml(base)), dialect=DIALECT_SQLITE)
    for t in _TABELLE_BASE_DICH:
        assert _basi(conn, t) == [base], t
    assert _basi(conn, "balances") == ["USD"]
    refs = conn.execute("SELECT DISTINCT currency_ref FROM net_worth_snapshots").fetchall()
    assert refs == [(base,)]


def test_base_non_dichiarata_con_valori_in_base_rifiutata_e_non_scrive(conn):
    """Righe con fx_rate/amount_base ma nessuna base dichiarata: la base non si
    inventa. Il guard di coerenza rifiuta prima di scrivere."""
    from connectors.ibkr.db import ExportIncoerente

    data = normalize(_xml(None))
    assert data.transactions[0].base_currency is None
    with pytest.raises(ExportIncoerente, match="non dichiara la valuta base"):
        write_normalized(conn, data, dialect=DIALECT_SQLITE)
    for t in _TABELLE_BASE:
        assert conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0, t


def test_riga_senza_valori_in_base_e_senza_base_dichiarata_usa_la_nativa():
    """Un'azione societaria senza fxRateToBase non ha nulla da qualificare: riceve
    la propria valuta (regola «base = nativa»), cosi' un import
    `--solo corporate_actions` da un file senza sezione «in base» resta possibile."""
    data = normalize(_xml(None, fx_sulle_azioni=False))
    (ca,) = data.corporate_actions
    assert ca.fx_rate is None and ca.base_currency == "USD"


def test_due_serie_nella_stessa_data_e_upsert_sulla_coppia(conn):
    """Chiave (snapshot_date, currency_ref): una riga CHF puo' affiancare la EUR della
    stessa data; rieseguire l'export EUR aggiorna la sua riga e non tocca la CHF."""
    write_normalized(conn, normalize(_xml("EUR")), dialect=DIALECT_SQLITE)
    conn.execute(
        "INSERT INTO net_worth_snapshots (snapshot_date, total_assets, net_worth, currency_ref) "
        "VALUES ('2026-01-09', 95, 95, 'CHF')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO net_worth_snapshots (snapshot_date, total_assets, net_worth, currency_ref) "
            "VALUES ('2026-01-09', 1, 1, 'EUR')")
    # due valute in DB non sono un errore: l'export EUR riscrive la sua riga
    data = normalize(_xml("EUR").replace('total="101"', 'total="102"'))
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    righe = conn.execute(
        "SELECT snapshot_date, currency_ref, CAST(net_worth AS REAL) FROM net_worth_snapshots "
        "ORDER BY snapshot_date, currency_ref").fetchall()
    assert righe == [("2026-01-08", "EUR", 100.0), ("2026-01-09", "CHF", 95.0),
                     ("2026-01-09", "EUR", 102.0)]


def test_reimport_non_cambia_la_base_ne_duplica(conn):
    data = normalize(_xml("EUR"))
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    prima = {t: conn.execute(f"SELECT * FROM {t} ORDER BY id").fetchall()
             for t in _TABELLE_BASE + ("net_worth_snapshots",)}
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    dopo = {t: conn.execute(f"SELECT * FROM {t} ORDER BY id").fetchall() for t in prima}
    assert dopo == prima
