"""Builders of invented Flex exports for the realized-gains tests (format of IBKR, made-up data)."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"


def attrs(**kw) -> str:
    return " ".join(f'{k}="{v}"' for k, v in kw.items() if v is not None)


def trade(tx, day, symbol, quantity, pnl, *, conid="100", isin="US0000000001", price=10,
          commission=-1, ccy="USD", fx="0.9", trade_id=None, **extra) -> str:
    """`pnl=None` = the export has no such field."""
    a = dict(accountId="U0000001", currency=ccy, fxRateToBase=fx, assetCategory="STK",
             subCategory="COMMON", symbol=symbol, conid=conid, isin=isin, tradeDate=day,
             levelOfDetail="EXECUTION", transactionType="ExchTrade",
             tradeID=trade_id if trade_id is not None else f"T{tx}", transactionID=tx,
             quantity=quantity, tradePrice=price, proceeds=-float(quantity) * price,
             ibCommission=commission, ibCommissionCurrency=ccy, fifoPnlRealized=pnl)
    return f"<Trade {attrs(**(a | extra))}/>"


def action(tx, day, symbol, quantity, pnl="0", *, conid="100", isin="US0000000001",
           action_id="A1", type="RS", ccy="USD", fx="0.9", proceeds="0", **extra) -> str:
    a = dict(accountId="U0000001", currency=ccy, fxRateToBase=fx, assetCategory="STK",
             symbol=symbol, conid=conid, isin=isin, reportDate=day, dateTime=f"{day};202500",
             levelOfDetail="DETAIL", type=type, actionID=action_id, transactionID=tx,
             quantity=quantity, proceeds=proceeds, amount="0", value="0", fifoPnlRealized=pnl)
    return f"<CorporateAction {attrs(**(a | extra))}/>"


def position(day, symbol, quantity=10, *, conid="100", isin="US0000000001", ccy="USD",
             cost=10, price=12, fx="0.9") -> str:
    return "<OpenPosition " + attrs(
        accountId="U0000001", symbol=symbol, conid=conid, isin=isin, assetCategory="STK",
        currency=ccy, position=quantity, costBasisPrice=cost, positionValue=quantity * price,
        fxRateToBase=fx, reportDate=day) + "/>"


def export(first, last, trades="", actions="", positions="", *, nav=(), base="EUR",
           trades_section=True, actions_section=True, cash=0) -> str:
    navs = "".join(f'<EquitySummaryByReportDateInBase accountId="U0000001" currency="{base}" '
                   f'reportDate="{d}" cash="{cash}" stock="{t}" total="{t + cash}"/>' for d, t in nav or [(last, 100)])
    section = f"<Trades>{trades}</Trades>" if trades_section else ""
    return (f'<FlexQueryResponse queryName="example" type="AF"><FlexStatements count="1">'
            f'<FlexStatement accountId="U0000001" fromDate="{first}" toDate="{last}">'
            f"<EquitySummaryInBase>{navs}</EquitySummaryInBase>"
            f"<OpenPositions>{positions}</OpenPositions>{section}"
            + (f"<CorporateActions>{actions}</CorporateActions>" if actions_section else "") +
            f"</FlexStatement></FlexStatements></FlexQueryResponse>")


REFUSED = ("<FlexStatementResponse><Status>Fail</Status><ErrorCode>1003</ErrorCode>"
           "<ErrorMessage>Statement is not available.</ErrorMessage></FlexStatementResponse>")


class FakeIbkr:
    """A Flex Web Service that knows one answer per year (a string, or an exception)."""

    def __init__(self, years: dict):
        self.years = years
        self.periods: list[tuple[str, str]] = []
        self.waits: list[float] = []

    def __call__(self, url, params):
        if "fd" in params:
            self.periods.append((params["fd"], params["td"]))
            answer = self.years.get(int(params["fd"][:4]), REFUSED)
            if isinstance(answer, Exception):
                raise answer
            if answer == REFUSED:
                return REFUSED
            return ("<FlexStatementResponse><Status>Success</Status><ReferenceCode>"
                    f"{params['fd']}</ReferenceCode><Url>https://flex.test/get</Url>"
                    "</FlexStatementResponse>")
        answer = self.years[int(params["q"][:4])]
        return answer(params["q"]) if callable(answer) else answer

    def sleep(self, seconds):
        self.waits.append(seconds)


def connect() -> sqlite3.Connection:
    sqlite3.register_adapter(Decimal, str)
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    c.execute("CREATE TABLE fx_rates (currency TEXT, date TEXT, rate_to_eur NUMERIC)")
    c.execute("CREATE TABLE benchmark_prices (symbol TEXT, date TEXT, close NUMERIC, "
              "currency TEXT, source TEXT)")
    return c


def d(text: str) -> date:
    return date.fromisoformat(text)
