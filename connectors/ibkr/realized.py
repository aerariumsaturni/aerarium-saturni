"""Realized gains: IBKR's own `fifoPnlRealized`, written to tables of their own.

The nightly run writes the rows of the export it has already downloaded. Then the years that are
not complete are asked for one by one (`fd`/`td` of the Flex Web Service), a few a night, until
the account's whole life is read. A year is asked for again only if it is not complete: the first
days of January complete last year once, and after that no extra request is made.

Nothing here touches `trades` or any other table, and nothing is ever estimated: a value IBKR
does not give is stored as missing, a year it does not send stays listed as missing.
"""

from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET
from calendar import isleap
from dataclasses import dataclass, field, fields
from datetime import date, timedelta
from typing import Any, Callable, Optional

from analytics.realized import Days, Row, first_year, join_days, swap_of, year_complete
from core import clock

from .config import IbkrConfig
from .db import DIALECT_POSTGRES, _ensure_account, _placeholder
from .fetch import FlexError, FlexNonTransientError, Transport, _default_transport, fetch
from .normalize import (
    _declared_base_currency,
    _extract_isin,
    _is_fx_conversion,
    _to_date,
    _to_decimal,
    corporate_action_details,
    trade_executions,
)

logger = logging.getLogger("connectors.ibkr.realized")

FIELD = "fifoPnlRealized"
TRADES, ACTIONS = "trades", "corporate_actions"   # the sections named in `detail`

# IBKR accepts 1 request a second and 10 a minute per token. A year takes two or more.
REQUEST_SPACING_S = 10.0
MAX_YEARS_PER_RUN = 3
MAX_ATTEMPTS = 4


@dataclass
class RealizedRow(Row):
    account_id: str = ""
    asset_category: Optional[str] = None
    sub_category: Optional[str] = None
    description: Optional[str] = None


@dataclass
class Export:
    """What one export says about realized gains."""
    rows: list[RealizedRow] = field(default_factory=list)
    days: Optional[Days] = None               # the period the statement declares
    has_trades_section: bool = False
    no_field: set[str] = field(default_factory=set)   # sections without a usable value
    first_activity: Optional[date] = None


# --- parsing --------------------------------------------------------------------------------

def _row(a: dict[str, str], kind: str, day: date, account: str, base: Optional[str],
         **extra: Any) -> RealizedRow:
    return RealizedRow(
        transaction_id=(a.get("transactionID") or "").strip(), kind=kind, date=day,
        account_id=a.get("accountId") or account, symbol=a.get("symbol", ""),
        conid=a.get("conid") or None, isin=_extract_isin(a),
        asset_category=a.get("assetCategory") or None, sub_category=a.get("subCategory") or None,
        description=a.get("description") or None, quantity=_to_decimal(a.get("quantity")),
        currency=a.get("currency", ""), realized=_to_decimal(a.get(FIELD)),
        fx_rate=_to_decimal(a.get("fxRateToBase")), base_currency=base, **extra)


def _trades(statement, account: str, base: Optional[str], out: Export) -> None:
    """The rows of every operation that closes something. All the rows of the operation: a
    cancelled and rebooked one is right only as the sum of the three."""
    rows: list[tuple[str, bool, dict[str, str]]] = []
    for a in trade_executions(statement):
        if _is_fx_conversion(a):
            continue
        value = _to_decimal(a.get(FIELD))
        indicator = (a.get("openCloseIndicator") or "").upper()
        cancel = (a.get("transactionType") or "").strip().lower() == "tradecancel"
        if FIELD not in a or (value is None and not indicator and not cancel):
            out.no_field.add(TRADES)
            return
        operation = ((a.get("tradeID") or "").strip() or (a.get("origTradeID") or "").strip()
                     or (a.get("transactionID") or "").strip())
        rows.append((operation, bool(value) or "C" in indicator, a))
    closing = {operation for operation, closes, _ in rows if closes}
    for operation, _, a in rows:
        if operation not in closing:
            continue
        day = _to_date(a.get("tradeDate"))
        if day is None or not (a.get("transactionID") or "").strip():
            # without a key or a day the row cannot be kept, and its year must not look complete
            out.no_field.add(TRADES)
            logger.warning("Realized gains: a trade without transactionID or tradeDate left out")
            continue
        out.rows.append(_row(a, "trade", day, account, base, trade_id=operation, action_id=None,
                             transaction_type=a.get("transactionType") or None,
                             price=_to_decimal(a.get("tradePrice")),
                             commission=_to_decimal(a.get("ibCommission")),
                             commission_currency=a.get("ibCommissionCurrency") or None))


def _actions(statement, account: str, base: Optional[str], out: Export) -> None:
    """Corporate actions that close something (a cash merger, cash for a fraction) and the ones
    that swap one security for another, needed to follow it."""
    groups: dict[str, list[dict[str, str]]] = {}
    for a in corporate_action_details(statement):
        key = a.get("actionID") or f"tx:{a.get('transactionID')}"
        groups.setdefault(key, []).append(a)
    for legs in groups.values():
        amounts = [(a.get("conid"), _to_decimal(a.get("quantity"))) for a in legs]
        swap = swap_of(amounts) is not None
        nothing_in = not any(q and q > 0 for _, q in amounts)
        for a in legs:
            value = _to_decimal(a.get(FIELD))
            quantity = _to_decimal(a.get("quantity"))
            unknown = value is None and bool(
                _to_decimal(a.get("proceeds")) or _to_decimal(a.get("amount"))
                or (quantity and quantity < 0 and nothing_in))
            if unknown:
                out.no_field.add(ACTIONS)
            if not (value or unknown or swap):
                continue
            day = _to_date(a.get("reportDate"))
            if day is None or not (a.get("transactionID") or "").strip():
                out.no_field.add(ACTIONS)
                logger.warning("Realized gains: a corporate action without transactionID or "
                               "reportDate left out")
                continue
            row = _row(a, "corporate_action", day, account, base, trade_id=None,
                       action_id=a.get("actionID") or None, transaction_type=a.get("type") or None,
                       price=None, commission=None, commission_currency=None)
            if value is None and not unknown:
                row.realized = _to_decimal("0")     # a swap closes nothing
            out.rows.append(row)


def parse_export(xml: str | bytes) -> Export:
    root = ET.fromstring(xml)
    if root.tag != "FlexQueryResponse":
        raise ValueError(f"unexpected root element {root.tag!r}")
    out = Export()
    for st in root.iter("FlexStatement"):
        account, base = st.get("accountId", ""), _declared_base_currency(st)
        first, last = _to_date(st.get("fromDate")), _to_date(st.get("toDate"))
        if first and last:
            out.days = join_days(out.days, (first, last))
        out.has_trades_section |= st.find(".//Trades") is not None
        _trades(st, account, base, out)
        _actions(st, account, base, out)
        activity = [_to_date(e.get("reportDate"))
                    for e in st.iter("EquitySummaryByReportDateInBase")
                    if _to_decimal(e.get("total"))]
        activity += [_to_date(e.get("tradeDate")) for e in st.iter("Trade")]
        activity = [d for d in activity if d]
        if activity:
            out.first_activity = min(filter(None, (out.first_activity, *activity)))
    return out


# --- writing --------------------------------------------------------------------------------

_COLS = tuple(f.name for f in fields(RealizedRow))


def _write_rows(cur, dialect: str, rows: list[RealizedRow]) -> None:
    ph = _placeholder(dialect)
    # As in the other tables, the base of the first write stays: the same sale read again after
    # the account changed its base currency keeps its exchange rate.
    same = ("realized_pnl.base_currency IS NULL "
            "OR realized_pnl.base_currency = excluded.base_currency")
    sets = [f"{c} = CASE WHEN {same} THEN excluded.{c} ELSE realized_pnl.{c} END"
            if c in ("fx_rate", "base_currency") else f"{c} = excluded.{c}"
            for c in _COLS if c != "transaction_id"]
    sql = (f"INSERT INTO realized_pnl ({', '.join(_COLS)}) "
           f"VALUES ({', '.join([ph] * len(_COLS))}) "
           f"ON CONFLICT (transaction_id) DO UPDATE SET {', '.join(sets)}")
    accounts: dict[str, int] = {}
    for r in rows:
        if r.account_id not in accounts:
            accounts[r.account_id] = _ensure_account(cur, dialect, r.account_id)
        values = {c: getattr(r, c) for c in _COLS}
        values |= {"account_id": accounts[r.account_id], "date": r.date.isoformat()}
        cur.execute(sql, tuple(values[c] for c in _COLS))


@dataclass
class Coverage:
    status: str = "pending"
    days: Optional[Days] = None
    detail: Optional[str] = None
    first_activity: Optional[date] = None
    asked_on: Optional[date] = None


def _day(value: Any) -> Optional[date]:
    return value if value is None or isinstance(value, date) else date.fromisoformat(str(value))


def _coverage(cur) -> dict[int, Coverage]:
    cur.execute("SELECT year, status, first_day, last_day, detail, first_activity, asked_on "
                "FROM realized_coverage")
    return {int(y): Coverage(status, (_day(a), _day(b)) if a and b else None, detail, _day(act),
                             _day(asked))
            for y, status, a, b, detail, act, asked in cur.fetchall()}


def _save(cur, dialect: str, year: int, c: Coverage) -> None:
    ph = _placeholder(dialect)
    cols = ("first_day", "last_day", "status", "detail", "first_activity", "asked_on")
    first, last = c.days or (None, None)
    cur.execute(
        f"INSERT INTO realized_coverage (year, {', '.join(cols)}) "
        f"VALUES ({', '.join([ph] * 7)}) ON CONFLICT (year) DO UPDATE SET "
        + ", ".join(f"{x} = excluded.{x}" for x in cols) + ", updated_at = CURRENT_TIMESTAMP",
        (year, *(d.isoformat() if d else None for d in (first, last)), c.status, c.detail,
         *(d.isoformat() if d else None for d in (c.first_activity, c.asked_on))))


def write_export(conn, export: Export, *, dialect: str = DIALECT_POSTGRES,
                 days: Optional[Days] = None, asked_on: Optional[date] = None) -> None:
    """Writes the rows of one export and what it says about the years it covers (`days`, or the
    period of the statement). Idempotent: the same export twice changes nothing."""
    cur = conn.cursor()
    _write_rows(cur, dialect, export.rows)
    days = days or export.days
    if days:
        known = _coverage(cur)
        for year in range(days[0].year, days[1].year + 1):
            c = known.get(year, Coverage())
            read = max(days[0], date(year, 1, 1)), min(days[1], date(year, 12, 31))
            c.asked_on = asked_on or c.asked_on
            if not export.has_trades_section:
                if c.status != "ok":
                    c.status, c.detail = "empty", None
            else:
                if TRADES not in export.no_field:
                    # days read while the field was missing do not count
                    c.days = join_days(c.days if c.status != "no_field" else None, read)
                c.status = "no_field" if export.no_field else "ok"
                c.detail = ",".join(sorted(export.no_field)) or None
                if export.first_activity and export.first_activity.year <= year:
                    c.first_activity = min(filter(None, (
                        c.first_activity, max(export.first_activity, read[0]))))
            _save(cur, dialect, year, c)
    conn.commit()


# --- the years still missing ----------------------------------------------------------------

def missing_years(conn, today: date, *, dialect: str = DIALECT_POSTGRES) -> dict[int, Coverage]:
    """The years from the account's first activity to now that are not complete, newest first.
    A year never read gets its row at once, so that it is visible as missing."""
    cur = conn.cursor()
    known = _coverage(cur)
    starts = [c.first_activity for c in known.values()]
    for sql in ("SELECT MIN(trade_date) FROM trades",
                "SELECT MIN(as_of_date) FROM positions",
                "SELECT MIN(snapshot_date) FROM net_worth_snapshots WHERE net_worth <> 0"):
        cur.execute(sql)
        starts.append(_day(cur.fetchone()[0]))
    starts = [d for d in starts if d]
    if not starts:
        return {}
    out = {}
    for year in range((today - timedelta(days=1)).year, first_year(min(starts)) - 1, -1):
        if year not in known:
            known[year] = Coverage()
            _save(cur, dialect, year, known[year])
        c = known[year]
        if c.status == "no_field" or not year_complete(year, c.days, today):
            out[year] = c
    conn.commit()
    return out


def _periods(year: int, today: date) -> list[Days]:
    """What to ask for one year. A request may cover 365 days: a leap year takes two."""
    end = min(date(year, 12, 31), today - timedelta(days=1))
    if isleap(year) and end > date(year, 6, 30):
        return [(date(year, 1, 1), date(year, 6, 30)), (date(year, 7, 1), end)]
    return [(date(year, 1, 1), end)]


def complete_years(conn, config: IbkrConfig, *, dialect: str = DIALECT_POSTGRES,
                   transport: Optional[Transport] = None,
                   sleep: Callable[[float], None] = time.sleep,
                   today: Optional[date] = None) -> None:
    """Asks IBKR for the years still missing, at most `MAX_YEARS_PER_RUN`, each at most once a
    day. A year that IBKR refuses or sends empty keeps what was read of it and stays missing."""
    today = today or clock.today()
    send = transport or _default_transport

    def spaced(url: str, params: dict) -> str:
        sleep(REQUEST_SPACING_S)
        return send(url, params)

    for _ in range(MAX_YEARS_PER_RUN):
        todo = [(y, c) for y, c in missing_years(conn, today, dialect=dialect).items()
                if c.asked_on != today]
        if not todo:
            return
        # never asked first, then the one that has waited longest; the newest among equals
        year, c = min(todo, key=lambda yc: (yc[1].asked_on or date.min, -yc[0]))
        problem: Optional[tuple[str, str]] = None
        stop = False
        for period in _periods(year, today):
            try:
                export = parse_export(fetch(config, spaced, period=period, sleep=sleep,
                                            max_attempts=MAX_ATTEMPTS))
            except (FlexError, ValueError, ET.ParseError) as exc:
                # a FlexError holds IBKR's own message, never the request
                problem = "refused", (str(exc)[:200] if isinstance(exc, FlexError)
                                      else type(exc).__name__)
                stop = isinstance(exc, FlexNonTransientError)
            except Exception as exc:  # noqa: BLE001 - network: the type only, the URL has the token
                problem, stop = ("refused", type(exc).__name__), True
            else:
                got = export.days
                if got is None or got[0] < period[0] or got[1] > period[1] \
                        or not export.has_trades_section:
                    problem = "empty", "no statement for these days"
                else:
                    # asked from the first day of the period: a later start is the account's own
                    write_export(conn, export, dialect=dialect, days=(period[0], got[1]),
                                 asked_on=today)
            if problem:
                break
        if problem:
            cur = conn.cursor()
            c = _coverage(cur).get(year, c)
            c.asked_on = today
            if c.status != "no_field":      # still the thing to put right
                c.status, c.detail = problem
            _save(cur, dialect, year, c)
            conn.commit()
            logger.warning("Realized gains of %d not read (%s), to be asked again another day",
                           year, problem[1])
            if stop:
                return
        else:
            logger.info("Realized gains of %d read", year)


def update_realized(conn, xml: str | bytes, config: Optional[IbkrConfig],
                    *, dialect: str = DIALECT_POSTGRES, **options: Any) -> None:
    """The step of the nightly run: the export just downloaded, then the missing years
    (`config` None = a local file, no network)."""
    export = parse_export(xml)
    write_export(conn, export, dialect=dialect)
    logger.info("Realized gains: %d rows", len(export.rows))
    if TRADES in export.no_field:
        missing_years(conn, options.get("today") or clock.today(), dialect=dialect)
        logger.warning("Realized gains: the Flex query does not export %s in the section Trades",
                       FIELD)
    elif config is not None:
        complete_years(conn, config, dialect=dialect, **options)
