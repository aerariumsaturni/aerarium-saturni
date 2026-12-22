"""Test del confine di immutabilità: filter_by_cutoff."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from connectors.ibkr.cutoff import STORICO_CUTOFF, filter_by_cutoff
from connectors.ibkr.normalize import (
    BalanceRow,
    NetWorthSnapshot,
    NormalizedData,
    PositionRow,
    TransactionRow,
)


def _sample() -> NormalizedData:
    """Dataset misto: una riga PRIMA e una DOPO il cutoff per ogni tabella."""
    return NormalizedData(
        positions=[
            PositionRow(account_id="U1", symbol="VWCE", asset_class="STK",
                        quantity=Decimal("1"), avg_cost=None, market_value=None,
                        currency="EUR", as_of_date=date(2025, 12, 31)),
            PositionRow(account_id="U1", symbol="VWCE", asset_class="STK",
                        quantity=Decimal("1"), avg_cost=None, market_value=None,
                        currency="EUR", as_of_date=date(2026, 1, 2)),
        ],
        balances=[
            BalanceRow(account_id="U1", balance=Decimal("10"), currency="EUR",
                       as_of_date=date(2025, 6, 30)),
            BalanceRow(account_id="U1", balance=Decimal("20"), currency="EUR",
                       as_of_date=date(2026, 1, 1)),
        ],
        snapshots=[
            NetWorthSnapshot(account_id="U1", snapshot_date=date(2025, 12, 31),
                             total_assets=Decimal("100"), cash=None, stock=None,
                             currency_ref="EUR"),
            NetWorthSnapshot(account_id="U1", snapshot_date=date(2026, 1, 1),
                             total_assets=Decimal("101"), cash=None, stock=None,
                             currency_ref="EUR"),
        ],
        transactions=[
            TransactionRow(account_id="U1", date=date(2024, 5, 1), amount=Decimal("5"),
                           currency="EUR", amount_base=Decimal("5"), fx_rate=Decimal("1"),
                           description=None, raw_ref="ibkr:1", category="deposit"),
            TransactionRow(account_id="U1", date=date(2026, 3, 1), amount=Decimal("5"),
                           currency="EUR", amount_base=Decimal("5"), fx_rate=Decimal("1"),
                           description=None, raw_ref="ibkr:2", category="deposit"),
        ],
    )


def test_cutoff_is_2026_01_01():
    assert STORICO_CUTOFF == date(2026, 1, 1)


def test_historical_keeps_only_before_cutoff():
    out = filter_by_cutoff(_sample(), historical=True)
    assert [p.as_of_date for p in out.positions] == [date(2025, 12, 31)]
    assert [b.as_of_date for b in out.balances] == [date(2025, 6, 30)]
    assert [s.snapshot_date for s in out.snapshots] == [date(2025, 12, 31)]
    assert [t.raw_ref for t in out.transactions] == ["ibkr:1"]


def test_live_keeps_only_from_cutoff_onward():
    out = filter_by_cutoff(_sample(), historical=False)
    assert [p.as_of_date for p in out.positions] == [date(2026, 1, 2)]
    assert [b.as_of_date for b in out.balances] == [date(2026, 1, 1)]
    assert [s.snapshot_date for s in out.snapshots] == [date(2026, 1, 1)]
    assert [t.raw_ref for t in out.transactions] == ["ibkr:2"]


def test_does_not_mutate_input():
    data = _sample()
    filter_by_cutoff(data, historical=True)
    assert len(data.positions) == 2      # input intatto
    assert len(data.balances) == 2
    assert len(data.snapshots) == 2
    assert len(data.transactions) == 2
