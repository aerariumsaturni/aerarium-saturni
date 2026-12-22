"""Realized gains, the pure part: which years are complete, which rows are one sale and which
securities are one security. Shared by the IBKR import and the API. No network, and one question
to the database: whether anything is still held.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Optional

Days = tuple[date, date]
_DAY = timedelta(days=1)
# After this many refusals in a row, IBKR probably does not have the year.
REFUSALS_BEFORE_MONTHLY = 3


# --- the years ------------------------------------------------------------------------------

def _next_weekday(d: date) -> date:
    while d.weekday() > 4:
        d += _DAY
    return d


def _previous_weekday(d: date) -> date:
    while d.weekday() > 4:
        d -= _DAY
    return d


def join_days(old: Optional[Days], new: Days) -> Days:
    """The days read so far, with `new` added. IBKR may start or end a period on the nearest
    working day, so a weekend between the two is no gap. With a real gap only `new` counts."""
    if old is None:
        return new
    (first, second) = sorted((old, new))
    if _next_weekday(first[1] + _DAY) < second[0]:
        return new
    return first[0], max(first[1], second[1])


def year_complete(year: int, days: Optional[Days], today: date) -> bool:
    """Whether the days read cover the whole year. The year of yesterday is still running: only
    its start can be missing (on 1 January the statement of 31 December may not exist yet)."""
    if days is None or days[0] > _next_weekday(date(year, 1, 1)):
        return False
    return year >= (today - _DAY).year or days[1] >= _previous_weekday(date(year, 12, 31))


def first_year(first_activity: date) -> int:
    """The year the account began, for what is known. An account that already has money on the
    first working days of a year began before it."""
    y = first_activity.year
    return y - 1 if began_before(first_activity, date(y, 1, 1)) else y


def began_before(first_activity: date, day: date) -> bool:
    """Whether an account with money or a trade on `first_activity` was there before `day`:
    already at work on the first working days."""
    return first_activity <= _next_weekday(day + _DAY)


# --- one sale -------------------------------------------------------------------------------

@dataclass
class Row:
    """One row of `realized_pnl`."""
    transaction_id: str
    kind: str
    trade_id: Optional[str]
    action_id: Optional[str]
    transaction_type: Optional[str]
    date: date
    symbol: str
    conid: Optional[str]
    isin: Optional[str]
    quantity: Optional[Decimal]
    price: Optional[Decimal]
    currency: str
    commission: Optional[Decimal]
    commission_currency: Optional[str]
    realized: Optional[Decimal]
    fx_rate: Optional[Decimal]
    base_currency: Optional[str]


@dataclass
class Sale:
    """What was closed by one operation: the signed sum of its IBKR rows."""
    row: Row                        # the row that stands: date, price, exchange rate
    quantity: Decimal
    commission: Optional[Decimal]   # already inside `realized`
    commission_currency: Optional[str]
    realized: Optional[Decimal]     # None = IBKR did not give it on every row


def _is_cancel(r: Row) -> bool:
    return (r.transaction_type or "").strip().lower() == "tradecancel"


def sales(rows: Iterable[Row]) -> list[Sale]:
    """One `Sale` per operation. IBKR writes a cancelled and rebooked execution as three rows of
    one trade id: only their sum is what happened."""
    groups: dict[tuple, list[Row]] = {}
    for r in rows:
        if r.kind == "trade":
            key: tuple = ("trade", r.trade_id or r.transaction_id)
        else:
            key = ("action", r.action_id or r.transaction_id, r.conid or r.symbol)
        groups.setdefault(key, []).append(r)
    out = []
    for group in groups.values():
        group.sort(key=lambda r: (r.date, len(r.transaction_id), r.transaction_id))
        standing = [r for r in group if not _is_cancel(r)] or group
        realized = None
        if all(r.realized is not None for r in group):
            realized = sum((r.realized for r in group), Decimal(0))
        quantity = sum((r.quantity or Decimal(0) for r in group), Decimal(0))
        paid = [r for r in group if r.commission]
        currencies = {r.commission_currency or r.currency for r in paid}
        commission = sum((r.commission for r in paid), Decimal(0)) if len(currencies) < 2 else None
        if realized == 0 and (group[0].kind != "trade" or (quantity == 0 and not commission)):
            continue    # only swaps one security for another, or cancelled and never rebooked
        out.append(Sale(standing[-1], quantity, commission,
                        next(iter(currencies)) if len(currencies) == 1 else None, realized))
    return sorted(out, key=lambda s: (s.row.date, len(s.row.transaction_id),
                                      s.row.transaction_id), reverse=True)


# --- one security ---------------------------------------------------------------------------

@dataclass
class Position:
    """A row of the latest positions snapshot."""
    symbol: str
    conid: Optional[str]
    isin: Optional[str]
    date: date


@dataclass
class Security:
    id: str
    symbol: str                     # the latest one
    former_symbols: list[str]
    isin: Optional[str]
    held_as: list[str] = field(default_factory=list)   # its symbols among the positions


def node(x: Row | Position) -> tuple[str, str]:
    if x.conid:
        return "conid", x.conid
    return ("isin", x.isin) if x.isin else ("symbol", x.symbol)


def swap_of(legs: Iterable[tuple[Optional[str], Optional[Decimal]]]) -> Optional[tuple[str, str]]:
    """`(old, new)` when the (conid, quantity) rows of one corporate action take one security out
    and put one other in: a split, a merger into shares, a new identifier. Not a spin-off
    (nothing goes out), nor an action that hands out several securities."""
    net: dict[str, Decimal] = {}
    for conid, quantity in legs:
        if conid and quantity:
            net[conid] = net.get(conid, Decimal(0)) + quantity
    gone = [c for c, q in net.items() if q < 0]
    come = [c for c, q in net.items() if q > 0]
    return (gone[0], come[0]) if len(gone) == len(come) == 1 else None


def group_securities(rows: list[Row], positions: list[Position]) -> dict[tuple[str, str], Security]:
    """`node(x)` -> its security. Two conids are one security when a corporate action swapped one
    for the other, or when they have the same ISIN."""
    parent: dict[tuple[str, str], tuple[str, str]] = {}

    def find(n: tuple[str, str]) -> tuple[str, str]:
        parent.setdefault(n, n)
        while parent[n] != n:
            n = parent[n]
        return n

    actions: dict[str, list[Row]] = {}
    for x in (*rows, *positions):
        find(node(x))
        if x.isin:
            parent[find(node(x))] = find(("isin", x.isin))
        if isinstance(x, Row) and x.kind == "corporate_action" and x.action_id:
            actions.setdefault(x.action_id, []).append(x)
    came_in = set()
    for action, legs in actions.items():
        swap = swap_of((r.conid, r.quantity) for r in legs)
        if swap:
            came_in.add((action, swap[1]))
            parent[find(("conid", swap[0]))] = find(("conid", swap[1]))

    # names of each group, oldest first: on the day of a swap the new name is the later one
    names: dict[tuple[str, str], list[tuple]] = {}
    held: dict[tuple[str, str], list[str]] = {}
    for r in rows:
        rank = 1 if r.kind == "trade" else 2 if (r.action_id, r.conid) in came_in else 0
        names.setdefault(find(node(r)), []).append((r.date, rank, r.symbol, r.isin, r.conid))
    for p in positions:
        root = find(node(p))
        names.setdefault(root, []).append((p.date, 3, p.symbol, p.isin, p.conid))
        held.setdefault(root, []).append(p.symbol)

    securities = {}
    for root, seen in names.items():
        seen.sort(key=lambda s: s[:3])
        latest = seen[-1]
        now = {latest[2], *held.get(root, [])}
        former = [s for s in dict.fromkeys(s[2] for s in reversed(seen)) if s not in now]
        isin = next((s[3] for s in reversed(seen) if s[3]), None)
        securities[root] = Security(latest[4] or isin or latest[2], latest[2], former, isin,
                                    held.get(root, []))
    return {n: securities[find(n)] for n in list(parent) if find(n) in securities}


def nothing_held(conn: Any, as_of: Optional[date], asset_classes: Iterable[Optional[str]]) -> bool:
    """Whether the account holds nothing any more, although the latest positions (of `as_of`, of
    these classes) list something: an account without positions writes no new rows. The account
    value says it, when it is newer and has nothing in stocks (and ETFs); for other classes only
    when it is all cash. A value with no such detail, or an export without the positions section
    while something is held, proves nothing."""
    cur = conn.cursor()
    cur.execute("SELECT snapshot_date, net_worth, breakdown_json FROM net_worth_snapshots "
                "ORDER BY snapshot_date DESC LIMIT 1")
    row = cur.fetchone()
    if as_of is None or row is None or row[2] is None:
        return False
    parts = row[2] if isinstance(row[2], dict) else json.loads(row[2])
    cash, stock = parts.get("cash"), parts.get("stock")
    if date.fromisoformat(str(row[0])) <= as_of or stock is None or stock != 0:
        return False
    return (all(c == "STK" for c in asset_classes)
            or (cash is not None and abs(float(row[1]) - cash) < 0.01))


def decimal(value: Any) -> Optional[Decimal]:
    """A number of the database (Decimal, float or text) as Decimal."""
    return None if value is None else Decimal(str(value))
