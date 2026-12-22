"""Test di IDEMPOTENZA della scrittura DB.

Dimostra in modo eseguibile che riapplicare le stesse righe NON duplica.
Stand-in: SQLite in-memory (Postgres non disponibile senza Docker sul Mac).
La logica testata è la stessa (UPSERT su chiavi univoche identiche a db/schema.sql).
Verifica su Postgres reale = prova su un Postgres reale.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.ibkr.db import DIALECT_SQLITE, write_normalized
from connectors.ibkr.normalize import normalize

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"

# sqlite3 non gestisce nativamente Decimal (a differenza di psycopg/Postgres).
# Registriamo un adapter SOLO per lo stand-in di test: Decimal -> str, così la
# precisione è preservata. Nel run reale Postgres riceve Decimal direttamente.
sqlite3.register_adapter(Decimal, str)


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _count(conn, table: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_first_write_inserts_rows(conn, sample_xml):
    data = normalize(sample_xml)
    counts = write_normalized(conn, data, dialect=DIALECT_SQLITE)
    # 3 reportDate distinti -> 3 snapshot (storico Net Worth); 0 transactions
    # (fixture senza CashTransaction), 0 trades (fixture senza sezione Trades) e 0
    # azioni societarie (sezione assente: nessun errore, migr. 009)
    assert counts == {"positions": 3, "balances": 2, "snapshots": 3,
                      "transactions": 0, "trades": 0, "corporate_actions": 0}
    assert _count(conn, "positions") == 3
    assert _count(conn, "balances") == 2
    assert _count(conn, "net_worth_snapshots") == 3
    # un solo account creato per le tre posizioni dello stesso conto
    assert _count(conn, "accounts") == 1


def test_reapply_does_not_duplicate(conn, sample_xml):
    """Rieseguire lo stesso import NON crea righe duplicate (idempotenza)."""
    data = normalize(sample_xml)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    # seconda passata identica
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    # terza passata identica
    write_normalized(conn, data, dialect=DIALECT_SQLITE)

    assert _count(conn, "positions") == 3
    assert _count(conn, "balances") == 2
    # idempotenza dello storico: 3 snapshot restano 3 anche dopo 3 import
    assert _count(conn, "net_worth_snapshots") == 3
    assert _count(conn, "accounts") == 1


def test_position_base_columns_persisted(conn, sample_xml):
    """Le nuove colonne (market_value_base, sub_category, fx_rate) finiscono nel DB."""
    data = normalize(sample_xml)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    row = conn.execute(
        "SELECT market_value_base, fx_rate, sub_category "
        "FROM positions WHERE symbol = 'VWCE'"
    ).fetchone()
    assert float(row[0]) == pytest.approx(49025.88)  # market_value_base
    assert float(row[1]) == pytest.approx(0.92)       # fx_rate
    assert row[2] == "ETF"                            # sub_category


def test_transactions_upsert_idempotent(conn):
    """Rieseguire lo stesso import di CashTransaction NON duplica le righe (idempotenza)."""
    from connectors.ibkr.normalize import normalize
    from connectors.ibkr.db import write_normalized, DIALECT_SQLITE

    # stessa costante XML usata in test_normalize.py
    CASH_TX_XML = """<FlexQueryResponse>
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20260101" toDate="20260619">
      <!-- la base dichiarata (EUR) qualifica amount_base/fx_rate delle righe -->
      <EquitySummaryInBase>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="EUR" reportDate="20260619" total="1000" cash="0" stock="1000"/>
      </EquitySummaryInBase>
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

    data = normalize(CASH_TX_XML)
    c1 = write_normalized(conn, data, dialect=DIALECT_SQLITE)
    c2 = write_normalized(conn, data, dialect=DIALECT_SQLITE)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM transactions")
    # dividendi: 3 movimenti (2 depositi/prelievi + 1 dividendo), non 6 dopo il re-run
    assert cur.fetchone()[0] == 3
    assert c1["transactions"] == 3 and c2["transactions"] == 3


def test_reapply_updates_values(conn, sample_xml):
    """Un re-import con valore aggiornato fa UPDATE in place, non una nuova riga."""
    data = normalize(sample_xml)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)

    # simuliamo un nuovo import del giorno CORRENTE con NAV cambiato
    current = max(data.snapshots, key=lambda s: s.snapshot_date)
    current.total_assets = current.total_assets + 1000
    write_normalized(conn, data, dialect=DIALECT_SQLITE)

    # lo storico resta di 3 righe (update in place, nessun duplicato)
    assert _count(conn, "net_worth_snapshots") == 3
    new_total = conn.execute(
        "SELECT total_assets FROM net_worth_snapshots "
        "WHERE snapshot_date = (SELECT max(snapshot_date) FROM net_worth_snapshots)"
    ).fetchone()[0]
    assert float(new_total) == pytest.approx(100863.75)
