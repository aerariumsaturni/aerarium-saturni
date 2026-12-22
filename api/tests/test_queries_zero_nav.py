"""Snapshot iniziali a NAV 0 (conto aperto ma non ancora finanziato) NON devono far
esplodere il calcolo TWR per divisione per NAV precedente = 0.

La serie NAV usata per TWR deve partire dal primo giorno FINANZIATO (NAV != 0);
i giorni pre-finanziamento non hanno un rendimento definito.
"""
from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from api.queries import get_summary, get_timeseries

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)


@pytest.fixture()
def conn_zero_prefix():
    """DB con un prefisso di giorni a NAV 0 prima del primo finanziamento."""
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.execute("INSERT INTO accounts (source, name, type) VALUES ('ibkr', 'A', 'broker')")
    # 2025-02-03: conto aperto, NAV 0; poi finanziato.
    for d, nav in [("2025-02-03", 0.0), ("2025-02-06", 500.0), ("2025-02-07", 550.0)]:
        c.execute(
            "INSERT INTO net_worth_snapshots "
            "(snapshot_date, total_assets, total_liabilities, net_worth, currency_ref) "
            "VALUES (?, ?, 0, ?, 'EUR')",
            (d, nav, nav),
        )
    c.commit()
    yield c
    c.close()


def test_summary_max_ignora_prefisso_nav_zero(conn_zero_prefix):
    # NON deve sollevare ValueError per "NAV precedente = 0".
    s = get_summary(conn_zero_prefix, "MAX")
    assert s["nav"] == pytest.approx(550.0)
    # Base TWR = primo giorno finanziato (500) → 550/500 - 1 = +10%.
    assert s["twr"] == pytest.approx(0.10)


def test_timeseries_max_parte_dal_primo_giorno_finanziato(conn_zero_prefix):
    ts = get_timeseries(conn_zero_prefix, "MAX")
    dates = [p["date"] for p in ts["points"]]
    assert dates, "la serie non deve essere vuota"
    assert dates[0] == "2025-02-06"          # il giorno a NAV 0 è escluso
    assert "2025-02-03" not in dates
