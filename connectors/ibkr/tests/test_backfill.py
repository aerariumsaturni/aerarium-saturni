"""Test del backfill storico: legge XML da file, tiene solo il pre-cutoff,
scrive idempotente. Stand-in SQLite (Postgres non disponibile senza Docker)."""
from __future__ import annotations

import logging
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.ibkr.backfill import _expand_paths, load_and_merge, prepare_backfill
from connectors.ibkr.db import DIALECT_SQLITE, write_normalized

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"
sqlite3.register_adapter(Decimal, str)

# Finestra 2024: 1 snapshot + 1 deposito pre-cutoff.
XML_2024 = """<FlexQueryResponse>
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20240101" toDate="20241231">
      <EquitySummaryInBase>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="EUR"
          reportDate="20241231" cash="100" stock="900" total="1000"/>
      </EquitySummaryInBase>
      <CashTransactions>
        <CashTransaction accountId="U1234567" currency="EUR" fxRateToBase="1"
          amount="500" type="Deposits &amp; Withdrawals" dateTime="20240301;120000"
          settleDate="20240301" transactionID="A1" description="Bonifico"
          levelOfDetail="DETAIL"/>
      </CashTransactions>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""

# Finestra 2025 con una riga 2026 di sconfinamento (deve essere SCARTATA dal backfill).
XML_2025 = """<FlexQueryResponse>
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20250101" toDate="20260101">
      <EquitySummaryInBase>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="EUR"
          reportDate="20251231" cash="150" stock="950" total="1100"/>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="EUR"
          reportDate="20260101" cash="160" stock="960" total="1120"/>
      </EquitySummaryInBase>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _write(tmp_path: Path) -> list[Path]:
    f24 = tmp_path / "ibkr-2024.xml"
    f24.write_text(XML_2024, encoding="utf-8")
    f25 = tmp_path / "ibkr-2025.xml"
    f25.write_text(XML_2025, encoding="utf-8")
    return [f24, f25]


def test_expand_paths_no_match_returns_empty(caplog):
    with caplog.at_level(logging.WARNING):
        out = _expand_paths(["/tmp/nessun-file-storico-*.xml"])
    assert out == []
    assert any("Nessun file" in r.message for r in caplog.records)


def test_load_and_merge_concatenates_all_rows(tmp_path):
    merged = load_and_merge(_write(tmp_path))
    # 3 snapshot grezzi (2024-12-31, 2025-12-31, 2026-01-01), 1 transazione
    assert len(merged.snapshots) == 3
    assert len(merged.transactions) == 1


def test_prepare_backfill_drops_post_cutoff(tmp_path):
    data = prepare_backfill(_write(tmp_path))
    snap_dates = sorted(s.snapshot_date for s in data.snapshots)
    assert snap_dates == [date(2024, 12, 31), date(2025, 12, 31)]
    assert all(s.snapshot_date < date(2026, 1, 1) for s in data.snapshots)


def test_backfill_writes_idempotently(tmp_path, conn):
    data = prepare_backfill(_write(tmp_path))
    c1 = write_normalized(conn, data, dialect=DIALECT_SQLITE)
    c2 = write_normalized(conn, data, dialect=DIALECT_SQLITE)
    n_snap = conn.execute("SELECT COUNT(*) FROM net_worth_snapshots").fetchone()[0]
    n_tx = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    assert n_snap == 2          # 2 snapshot pre-cutoff, non 4 dopo il re-run
    assert n_tx == 1
    assert c1["snapshots"] == 2
    assert c2["snapshots"] == 2


def test_solo_alcune_tabelle_lascia_intatte_le_altre(tmp_path):
    """`--solo trades`: il re-import dopo la migrazione 008 riscrive SOLO le operazioni.

    I movimenti non-EUR gia' scritti con il cambio BCE cambierebbero, se riscritti con
    quello di IBKR."""
    from connectors.ibkr.backfill import select_tables
    from connectors.ibkr.normalize import NormalizedData, TradeRow

    data = NormalizedData(
        snapshots=["s"], transactions=["t"], positions=["p"], balances=["b"],
        trades=[TradeRow(account_id="U1", trade_id="T", trade_date=date(2025, 1, 2),
                         symbol="X", currency="EUR", transaction_id="X1")],
    )
    solo = select_tables(data, ["trades"])
    assert len(solo.trades) == 1
    assert solo.snapshots == solo.transactions == solo.positions == solo.balances == []
    # nessun filtro = tutto, come prima
    assert select_tables(data, None) is data


def test_solo_rifiuta_una_tabella_sconosciuta():
    from connectors.ibkr.backfill import select_tables
    from connectors.ibkr.normalize import NormalizedData
    with pytest.raises(ValueError):
        select_tables(NormalizedData(), ["trade"])
