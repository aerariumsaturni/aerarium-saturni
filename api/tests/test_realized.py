"""`get_realized`, from the invented IBKR export to the answer of the API."""

from __future__ import annotations

import json
import os
import uuid
from datetime import date
from pathlib import Path

import pytest

from api import queries
from api.queries import get_realized
from api.tests.valuta_fixture import OGGI, build_conn, congela_oggi
from connectors.ibkr.db import DIALECT_SQLITE, write_normalized
from connectors.ibkr.normalize import normalize
from connectors.ibkr.realized import update_realized
from connectors.ibkr.tests.realized_xml import (
    REFUSED,
    FakeIbkr,
    action,
    connect,
    export,
    position,
    trade,
)
from connectors.ibkr.tests.test_realized import CONFIG
from core import clock

TODAY = date(2026, 6, 20)


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setattr(clock, "today", lambda now=None: TODAY)
    c = connect()
    for ccy, day, rate in (("CHF", "2025-01-02", 0.95), ("CHF", "2026-03-10", 0.92),
                           ("CHF", "2026-06-19", 0.90), ("USD", "2025-01-02", 1.05),
                           ("USD", "2026-03-10", 1.10), ("USD", "2026-06-19", 1.20)):
        c.execute("INSERT INTO fx_rates VALUES (?, ?, ?)", (ccy, day, rate))
    yield c
    c.close()


def sync(conn, trades="", actions="", positions="", *, base="EUR", older=None, first="20260101",
         nav=(("20260102", 0), ("20260202", 100)), **sections):
    """One nightly run. By default the account began in February 2026."""
    xml = export(first, "20260619", trades, actions, positions, nav=nav, base=base, **sections)
    write_normalized(conn, normalize(xml), dialect=DIALECT_SQLITE)
    update_realized(conn, xml, CONFIG, dialect=DIALECT_SQLITE, transport=FakeIbkr(older or {}),
                    sleep=lambda s: None, today=TODAY)
    conn.execute("DELETE FROM net_worth_snapshots WHERE net_worth = 0")


def only(answer):
    [s] = answer["securities"]
    return s


# --- one sale ---------------------------------------------------------------------------------

def test_the_commission_is_already_inside_and_is_not_subtracted_again(conn):
    sync(conn, trade("1", "20260310", "ACME", -5, "20", fx="1", ccy="EUR", commission=-2),
         positions=position("20260619", "ACME"))
    r = get_realized(conn)
    assert r["realized"] == 20 and r["sales_count"] == 1
    s = only(r)
    assert s["closed"] is False                          # a partial sale
    assert s["sales"] == [{
        "date": "2026-03-10", "kind": "sale", "quantity": 5, "price": 10, "currency": "EUR",
        "commission": -2, "commission_currency": "EUR", "realized": 20, "realized_native": 20}]


def test_a_cancelled_and_rebooked_sale_is_one_sale(conn):
    sync(conn, "".join([
        trade("1", "20260310", "ACME", -5, "18", trade_id="T", commission=-2, fx="1", ccy="EUR"),
        trade("2", "20260310", "ACME", 5, "-20", trade_id="", origTradeID="T", commission=0,
              transactionType="TradeCancel", fx="1", ccy="EUR"),
        trade("3", "20260310", "ACME", -5, "20", trade_id="T", commission=0, fx="1", ccy="EUR"),
        # cancelled and never rebooked: it did not happen
        trade("4", "20260311", "ACME", -5, "20", trade_id="U", commission=0, fx="1", ccy="EUR"),
        trade("5", "20260311", "ACME", 5, "-20", trade_id="", origTradeID="U", commission=0,
              transactionType="TradeCancel", fx="1", ccy="EUR"),
    ]))
    r = get_realized(conn)
    assert (r["realized"], r["sales_count"]) == (18, 1)
    assert only(r)["sales"][0]["quantity"] == 5 and only(r)["sales"][0]["commission"] == -2


def test_a_short_position_covered(conn):
    sync(conn, trade("1", "20260301", "ACME", -5, "0", fx="1", ccy="EUR")
         + trade("2", "20260310", "ACME", 5, "8", fx="1", ccy="EUR"))
    [sale] = only(get_realized(conn))["sales"]
    assert (sale["kind"], sale["realized"], sale["date"]) == ("cover", 8, "2026-03-10")


def test_a_value_ibkr_does_not_give_is_left_out_and_counted(conn):
    sync(conn, trade("1", "20260310", "ACME", -5, "20", fx="1", ccy="EUR"),
         action("3", "20260501", "BETA", -10, None, conid="300", isin="", type="TC", proceeds="9"))
    r = get_realized(conn)
    assert (r["realized"], r["without_pnl"], r["sales_count"]) == (20, 1, 2)
    beta = next(s for s in r["securities"] if s["symbol"] == "BETA")
    assert beta["realized"] is None and beta["sales"][0]["realized_native"] is None
    assert r["coverage"]["missing"] == [2026]
    assert r["per_anno"][0]["missing_field"] == ["corporate_actions"]


# --- currencies ---------------------------------------------------------------------------------

@pytest.mark.parametrize("base, fx, ccy, expected", [
    ("EUR", "0.9", "EUR", 100 * 0.9),                 # the rate of the IBKR row
    ("EUR", "0.9", "CHF", 100 * 0.9 * 0.92),          # then the ECB rate of the day of the sale
    ("CHF", "0.8", "CHF", 100 * 0.8),
    ("CHF", "0.8", "EUR", 100 * 0.8 / 0.92),
    ("USD", "1", "EUR", 100 / 1.10),
    ("USD", "1", "CHF", 100 / 1.10 * 0.92),
])
def test_converted_on_the_day_of_the_sale(conn, base, fx, ccy, expected):
    sync(conn, trade("1", "20260310", "ACME", -5, "100", fx=fx), base=base)
    assert get_realized(conn, ccy=ccy)["realized"] == pytest.approx(expected)


def test_a_sale_in_the_display_currency_is_not_converted(conn):
    sync(conn, trade("1", "20260310", "ACME", -5, "100", ccy="CHF", fx="1.07"))
    assert get_realized(conn, ccy="CHF")["realized"] == 100


def test_what_cannot_be_converted_stays_in_its_currency_and_out_of_the_total(conn):
    sync(conn, trade("1", "20260310", "ACME", -5, "20", fx="1", ccy="EUR")
         + trade("2", "20260311", "BETA", -5, "70", fx=None, ccy="GBP", conid="2", isin="GB2"),
         positions=position("20260619", "BETA", conid="2", isin="GB2"))
    r = get_realized(conn)
    assert r["realized"] == 20 and r["unconverted"] == [{"currency": "GBP", "realized": 70}]
    beta = next(s for s in r["securities"] if s["symbol"] == "BETA")
    assert beta["realized"] is None and beta["sales"][0]["realized_native"] == 70
    assert r["positions"][0]["realized"] is None and r["positions"][0]["total"] is None


# --- one security ---------------------------------------------------------------------------------

def test_a_reverse_split_with_a_new_ticker_is_one_security(conn):
    sync(conn, trade("1", "20260210", "ACME", -5, "20", fx="1", ccy="EUR", conid="100", isin="US1")
         + trade("4", "20260401", "ACMN", "-0.33", "1", fx="1", ccy="EUR", conid="200", isin="US2"),
         action("2", "20260401", "ACME.OLD", -300, conid="100", isin="US1")
         + action("3", "20260401", "ACMN", 10, conid="200", isin="US2"),
         position("20260619", "ACMN", conid="200", isin="US2"))
    s = only(get_realized(conn))
    assert (s["symbol"], s["former_symbols"], s["realized"], s["sales_count"], s["closed"]) == (
        "ACMN", ["ACME.OLD", "ACME"], 21, 2, False)


def test_sold_out_then_bought_again_under_another_conid_and_ticker(conn):
    trades = (trade("1", "20260210", "ACME", -5, "20", fx="1", ccy="EUR", conid="100")
              + trade("2", "20260501", "ACMX", 5, "0", fx="1", ccy="EUR", conid="900"))
    sync(conn, trades, positions=position("20260618", "OTHER", conid="7", isin="X7"))
    assert only(get_realized(conn))["closed"] is True
    sync(conn, trades, positions=position("20260619", "ACMX", conid="900"))
    s = only(get_realized(conn))
    assert (s["symbol"], s["former_symbols"], s["closed"]) == ("ACMX", ["ACME"], False)


def test_a_spin_off_is_another_security(conn):
    sync(conn, trade("1", "20260310", "ACME", -5, "20", fx="1", ccy="EUR", conid="1", isin="A")
         + trade("2", "20260511", "SPIN", -3, "5", fx="1", ccy="EUR", conid="2", isin="B"),
         action("3", "20260501", "SPIN", 3, conid="2", isin="B", type="SO"))
    assert [s["symbol"] for s in get_realized(conn)["securities"]] == ["ACME", "SPIN"]


def test_a_cash_merger_closes_the_security(conn):
    sync(conn, actions=action("3", "20260310", "BETA", -10, "55", type="TC", proceeds="500",
                              fx="1", ccy="EUR"))
    s = only(get_realized(conn))
    assert (s["realized"], s["closed"], s["sales"][0]["kind"]) == (55, True, "corporate_action")


# --- years ------------------------------------------------------------------------------------------

Y2025 = export("20250101", "20251231", trade("9", "20251230", "ACME", -5, "-7", fx="1", ccy="EUR"),
               nav=[("20250603", 50), ("20251231", 100)])
OLD = (("20260102", 100),)


def test_the_year_of_a_sale_is_its_trade_date(conn):
    sync(conn, trade("1", "20260310", "ACME", -5, "20", fx="1", ccy="EUR"), nav=OLD,
         older={2025: Y2025})
    r = get_realized(conn, 2025)
    assert (r["anno"], r["realized"], r["sales_count"], only(r)["realized"]) == (2025, -7, 1, -7)
    assert [(y["anno"], y["realized"], y["complete"]) for y in r["per_anno"]] == [
        (2026, 20, True), (2025, -7, True)]
    assert get_realized(conn)["realized"] == 13
    assert r["coverage"] == {
        "complete": True, "complete_from": 2025, "missing": [], "missing_section": []}


def test_a_refused_year_has_no_total_instead_of_zero(conn):
    conn.execute("INSERT INTO net_worth_snapshots (snapshot_date, net_worth) VALUES ('2025-05-05', 5)")
    sync(conn, trade("1", "20260310", "ACME", -5, "20", fx="1", ccy="EUR"), nav=OLD,
         older={2025: REFUSED})
    r = get_realized(conn, 2025)
    assert r["realized"] is None and r["securities"] == []
    assert r["coverage"] == {
        "complete": False, "complete_from": 2026, "missing": [2025], "missing_section": []}
    assert (r["per_anno"][1]["realized"], r["per_anno"][1]["status"]) == (None, "refused")


def test_a_year_read_without_sales_is_zero(conn):
    sync(conn, nav=OLD, older={2025: Y2025.replace("fifoPnlRealized=\"-7\"", "fifoPnlRealized=\"0\"")})
    r = get_realized(conn, 2025)
    assert r["realized"] == 0 and r["per_anno"][1]["complete"]


def test_a_query_without_the_field_names_the_section(conn):
    sync(conn, trade("1", "20260310", "ACME", -5, None),
         positions=position("20260619", "ACME"))
    r = get_realized(conn)
    assert r["realized"] is None and r["coverage"]["complete_from"] is None
    assert r["per_anno"][0]["missing_field"] == ["trades"]
    assert r["positions"][0]["realized"] is None


def test_before_the_first_run_nothing_is_claimed(conn):
    r = get_realized(conn)
    assert r["realized"] is None and r["per_anno"] == [] and not r["coverage"]["complete"]


# --- the position detail -------------------------------------------------------------------------------

def test_realized_unrealized_and_total_of_a_position_cover_every_year(conn):
    sync(conn, trade("1", "20260310", "ACME", -5, "100", fx="0.9"), nav=OLD, older={2025: Y2025},
         positions=position("20260619", "ACME", 10, cost=10, price=12, fx="0.8")
         + position("20260619", "NEW", 1, conid="5", isin="N5", ccy="EUR", fx="1"))
    r = get_realized(conn, 2025)              # the chosen year does not narrow the positions
    p = {x["symbol"]: x for x in r["positions"]}
    assert p["ACME"]["realized"] == pytest.approx(100 * 0.9 - 7)
    assert p["ACME"]["unrealized"] == pytest.approx(20 * 0.8)
    assert p["ACME"]["total"] == pytest.approx(100 * 0.9 - 7 + 20 * 0.8)
    assert p["NEW"] == {"symbol": "NEW", "realized": 0, "unrealized": 2, "total": 2,
                        "shared_with": []}


SOLD = trade("1", "20260612", "ACME", -10, "20", fx="1", ccy="EUR")


def _hold_until_the_12th(conn, **kw):
    conn.execute("DELETE FROM positions")
    write_normalized(conn, normalize(export("20260601", "20260611", positions=position(
        "20260611", "ACME", fx="1", ccy="EUR"), nav=[("20260611", 120)])), dialect=DIALECT_SQLITE)
    if kw:
        conn.execute("UPDATE positions SET asset_class = ?", (kw["asset_class"],))


def test_selling_the_last_holding_closes_it(conn):
    _hold_until_the_12th(conn)
    sync(conn, SOLD, nav=(("20260619", 0),), cash=140)       # money, no holdings, no positions rows
    r = get_realized(conn)
    assert only(r)["closed"] is True and r["positions"] == []


def test_a_query_without_the_positions_section_closes_nothing(conn):
    _hold_until_the_12th(conn)
    sync(conn, SOLD, nav=(("20260619", 120),), cash=20)      # the account still holds something
    r = get_realized(conn)
    assert only(r)["closed"] is False and len(r["positions"]) == 1


@pytest.mark.parametrize("total, closed", [(140, True), (500, False)])
def test_what_is_not_a_stock_is_gone_only_when_all_the_value_is_cash(conn, total, closed):
    _hold_until_the_12th(conn, asset_class="BOND")
    sync(conn, SOLD, nav=(("20260619", 0),), cash=140)
    conn.execute("UPDATE net_worth_snapshots SET net_worth = ? WHERE snapshot_date = '2026-06-19'",
                 (total,))
    assert only(get_realized(conn))["closed"] is closed


def _two_lines(conn, sold_as):
    sync(conn, "".join(trade(str(i), "20260310", "X", -1, p, fx="1", ccy="EUR", conid=c)
                       for i, (c, p) in enumerate(sold_as, 1)),
         positions=position("20260619", "ACMA", conid="1", fx="1", ccy="EUR")
         + position("20260619", "ACMB", conid="2", fx="1", ccy="EUR"))
    r = get_realized(conn)
    assert only(r)["sales_count"] == len(sold_as)
    return {p["symbol"]: (p["realized"], p["total"], p["shared_with"]) for p in r["positions"]}


def test_two_lines_of_one_security_have_each_its_own_sales(conn):
    assert _two_lines(conn, [("1", "30"), ("2", "5")]) == {
        "ACMA": (30, 50, []), "ACMB": (5, 25, [])}


def test_sales_that_belong_to_neither_line_are_shown_for_the_whole_security(conn):
    assert _two_lines(conn, [("1", "30"), ("7", "5")]) == {
        "ACMA": (35, None, ["ACMB"]), "ACMB": (35, None, ["ACMA"])}


# --- what IBKR or the query do not give -----------------------------------------------------------

def test_a_guessed_year_ibkr_refuses_does_not_make_the_rest_incomplete(conn):
    sync(conn, SOLD, nav=OLD, older={2025: REFUSED})
    r = get_realized(conn)
    assert r["coverage"] == {"complete": True, "complete_from": 2026, "missing": [],
                             "missing_section": []}
    y = r["per_anno"][1]
    assert (y["anno"], y["realized"], y["status"], y["unavailable"]) == (
        2025, None, "before_account", True)


def test_a_year_refused_three_times_is_unavailable_and_still_missing(conn):
    conn.execute("INSERT INTO realized_coverage (year, status, refusals) VALUES (2024, 'refused', 3)")
    conn.execute("INSERT INTO realized_coverage (year, status, refusals) VALUES (2025, 'refused', 2)")
    r = get_realized(conn)
    assert [y["unavailable"] for y in r["per_anno"]] == [False, True]
    assert r["coverage"]["missing"] == [2025, 2024]


def test_a_missing_corporate_actions_section_is_said_without_missing_years(conn):
    sync(conn, SOLD, actions_section=False)
    assert get_realized(conn)["coverage"] == {
        "complete": False, "complete_from": 2026, "missing": [],
        "missing_section": ["corporate_actions"]}


def test_a_missing_trades_section_is_named(conn):
    sync(conn, trades_section=False)
    r = get_realized(conn)
    assert r["realized"] is None and r["per_anno"][0]["missing_section"] == ["trades"]
    assert r["coverage"]["missing"] == [2026]


# --- nothing else moves -----------------------------------------------------------------------------------

def test_two_syncs_give_the_same_answer(conn):
    args = dict(trades=trade("1", "20260310", "ACME", -5, "20"), nav=OLD, older={2025: Y2025},
                positions=position("20260619", "ACME"))
    sync(conn, **args)
    first = json.dumps([get_realized(conn, y, c) for y in (None, 2025, 2026) for c in ("EUR", "CHF")])
    sync(conn, **args)
    assert first == json.dumps(
        [get_realized(conn, y, c) for y in (None, 2025, 2026) for c in ("EUR", "CHF")])


def test_every_other_answer_is_the_same_before_and_after(monkeypatch):
    congela_oggi(monkeypatch)
    monkeypatch.setattr(queries, "time", type("T", (), {"perf_counter": staticmethod(lambda: 0.0)}))
    c = build_conn()

    def answers():
        out = []
        for ccy in ("EUR", "CHF"):
            for f in ("get_summary", "get_timeseries", "get_liquidity", "get_benchmark",
                      "get_savings", "get_dividends"):
                out += [getattr(queries, f)(c, r, ccy=ccy) for r in ("1M", "YTD", "MAX")]
            out += [queries.get_costi(c, y, ccy=ccy) for y in (None, 2025, 2026)]
            out += [f(c, ccy=ccy) for f in (queries.get_allocation, queries.get_fire,
                                            queries.get_ready, queries.get_montecarlo)]
        return json.dumps(out, default=str)

    c.execute("DROP TABLE realized_pnl")
    c.execute("DROP TABLE realized_coverage")
    before = answers()
    from connectors.ibkr.tests.realized_xml import SCHEMA_SQLITE
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8").split("-- migr. 017")[1].split("\n", 1)[1])
    xml = export("20260101", "20260319", trade("1", "20260310", "AAPL", -5, "20")
                 + trade("2", "20250310", "AAPL", -5, "20"),
                 action("3", "20260311", "AAPL", -5, "9", proceeds="9"), nav=[("20260102", 100)])
    update_realized(c, xml, CONFIG, dialect=DIALECT_SQLITE, transport=FakeIbkr({2025: Y2025}),
                    sleep=lambda s: None, today=OGGI)
    assert c.execute("SELECT COUNT(*) FROM realized_pnl").fetchone()[0] == 4
    assert answers() == before
    c.close()


def test_the_route(monkeypatch):
    from fastapi.testclient import TestClient

    from api.main import _get_db_connection, app
    congela_oggi(monkeypatch)
    conn = build_conn()
    app.dependency_overrides[_get_db_connection] = lambda: conn
    try:
        body = TestClient(app).get("/api/realized?anno=2026&ccy=CHF").json()
    finally:
        app.dependency_overrides.clear()
    assert body["currency"] == "CHF" and body["anno"] == 2026


PG_DSN = os.environ.get("PG_TEST_ADMIN_DSN", "").strip()


@pytest.mark.skipif(not PG_DSN, reason="PG_TEST_ADMIN_DSN not set: Postgres run skipped here")
def test_postgres_gives_the_same_answer_as_sqlite_and_two_syncs_change_nothing(conn):
    psycopg = pytest.importorskip("psycopg")
    trades = (trade("1", "20260310", "ACME", -5, "20.123")
              + trade("2", "20260311", "ACME", -5, "3", ccy="CHF", fx="1.05"))
    actions = (action("3", "20260401", "ACME.OLD", -300)
               + action("4", "20260401", "ACMN", 10, conid="200", isin="US2"))
    args = dict(trades=trades, actions=actions, nav=OLD, older={2025: Y2025},
                positions=position("20260619", "ACMN", conid="200", isin="US2"))
    sync(conn, **args)
    name = f"test_realized_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(PG_DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        with psycopg.connect(f"{PG_DSN.rsplit('/', 1)[0]}/{name}") as pg:
            pg.execute((Path(__file__).resolve().parents[2] / "db" / "schema.sql").read_text(encoding="utf-8"))
            for row in conn.execute("SELECT currency, date, rate_to_eur FROM fx_rates").fetchall():
                pg.execute("INSERT INTO fx_rates (currency, date, rate_to_eur) VALUES (%s, %s, %s)", row)
            xml = export("20260101", "20260619", trades, actions, args["positions"], nav=OLD)
            dumps = []
            for _ in range(2):
                write_normalized(pg, normalize(xml))
                update_realized(pg, xml, CONFIG, transport=FakeIbkr(args["older"]),
                                sleep=lambda s: None, today=TODAY)
                dumps.append(pg.execute("SELECT * FROM realized_pnl ORDER BY 1").fetchall())
                for ccy in ("EUR", "CHF"):
                    assert get_realized(pg, ccy=ccy) == get_realized(conn, ccy=ccy)
            assert dumps[0] == dumps[1] and len(dumps[0]) == 5
    finally:
        with psycopg.connect(PG_DSN, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
