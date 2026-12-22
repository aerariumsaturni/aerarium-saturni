"""Un flusso (versamento/prelievo) datato in un giorno
SENZA snapshot NAV (weekend/festivo) deve essere agganciato al primo snapshot NAV
con data >= a quella del flusso, così il TWR lo neutralizza il giorno in cui il NAV
lo recepisce — invece di contarlo come rendimento.

Esempio (valori inventati): deposito di 5.000 datato domenica 2025-06-15; il NAV lo
recepisce lunedì 2025-06-16. Senza allineamento il TWR diventerebbe +500% su MAX.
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
def conn_weekend_deposit():
    """NAV ven 1000 → lun 6000; deposito domenica (senza snapshot) di 5000."""
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.execute("INSERT INTO accounts (source, name, type) VALUES ('ibkr', 'A', 'broker')")
    acc = c.execute("SELECT id FROM accounts").fetchone()[0]
    for d, nav in [("2025-06-13", 1000.0), ("2025-06-16", 6000.0)]:
        c.execute(
            "INSERT INTO net_worth_snapshots "
            "(snapshot_date, total_assets, total_liabilities, net_worth, currency_ref) "
            "VALUES (?, ?, 0, ?, 'EUR')",
            (d, nav, nav),
        )
    # Deposito di domenica 2025-06-15 (nessuno snapshot NAV quel giorno).
    c.execute(
        "INSERT INTO transactions "
        "(account_id, date, amount, currency, amount_base, fx_rate, raw_ref, category) "
        "VALUES (?, '2025-06-15', 5000, 'EUR', 5000, 1.0, 'ibkr:dep', 'deposit')",
        (acc,),
    )
    c.commit()
    yield c
    c.close()


def test_summary_neutralizza_deposito_in_giorno_senza_nav(conn_weekend_deposit):
    s = get_summary(conn_weekend_deposit, "MAX")
    # Il deposito non è guadagno: guadagno = 6000 - 1000 - 5000 = 0.
    assert s["guadagno"] == pytest.approx(0.0)
    # E NON deve apparire come rendimento: TWR ≈ 0 (non +500%).
    assert s["twr"] == pytest.approx(0.0, abs=1e-9)


def test_timeseries_twr_non_esplode_per_deposito_weekend(conn_weekend_deposit):
    ts = get_timeseries(conn_weekend_deposit, "MAX")
    pct_finale = ts["twr"][-1]["pct"]
    assert pct_finale == pytest.approx(0.0, abs=1e-6)
