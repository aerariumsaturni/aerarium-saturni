"""The import of realized gains: which rows are kept, which years are asked for and when."""

from __future__ import annotations

import logging
import sys
import types

import pytest

from connectors.ibkr import run as run_mod
from connectors.ibkr.config import IbkrConfig
from connectors.ibkr.db import DIALECT_SQLITE, write_normalized
from connectors.ibkr.normalize import normalize
from connectors.ibkr.realized import (
    MAX_YEARS_PER_RUN,
    complete_years,
    missing_years,
    parse_export,
    update_realized,
)
from connectors.ibkr.tests.realized_xml import (
    REFUSED,
    FakeIbkr,
    action,
    connect,
    d,
    export,
    position,
    trade,
)

CONFIG = IbkrConfig(flex_token="SECRETTOKEN", flex_query_id="9")
YTD = export("20260101", "20260619", trade("1", "20260310", "ACME", -5, "20"),
             nav=[("20260102", 100), ("20260619", 120)])
Y2025 = export("20250101", "20251231", trade("2", "20250310", "ACME", -5, "-7"),
               nav=[("20250603", 50), ("20251231", 100)])


@pytest.fixture()
def conn():
    c = connect()
    yield c
    c.close()


def nightly(conn, xml, ibkr=None, today="2026-06-20"):
    write_normalized(conn, normalize(xml), dialect=DIALECT_SQLITE)
    ibkr = ibkr or FakeIbkr({})
    update_realized(conn, xml, CONFIG, dialect=DIALECT_SQLITE, transport=ibkr,
                    sleep=ibkr.sleep, today=d(today))
    return ibkr


def years(conn):
    return {y: (status, a, b) for y, status, a, b in conn.execute(
        "SELECT year, status, first_day, last_day FROM realized_coverage ORDER BY year")}


# --- which rows -----------------------------------------------------------------------------

def test_only_rows_that_close_something_and_no_currency_conversion():
    out = parse_export(export("20260101", "20260619", "".join([
        trade("1", "20260110", "ACME", 10, "0"),
        trade("2", "20260310", "ACME", -5, "20"),
        trade("3", "20260311", "ACME", -5, "0", openCloseIndicator="C"),     # sold at cost
        trade("4", "20260312", "EUR.USD", -5, "3", assetCategory="CASH"),
        trade("5", "20260313", "ACME", 5, "8"),                              # a short covered
    ])))
    assert [r.transaction_id for r in out.rows] == ["2", "3", "5"]
    assert not out.no_field


def test_every_row_of_a_cancelled_and_rebooked_sale_is_kept():
    out = parse_export(export("20260101", "20260619", "".join([
        trade("1", "20260310", "ACME", -5, "18", trade_id="T"),
        trade("2", "20260310", "ACME", 5, "-20", trade_id="", origTradeID="T",
              transactionType="TradeCancel", commission=0),
        trade("3", "20260310", "ACME", -5, "20", trade_id="T", commission=0),
    ])))
    assert {r.trade_id for r in out.rows} == {"T"} and len(out.rows) == 3


def test_a_query_without_the_field_invents_nothing():
    out = parse_export(export("20260101", "20260619", trade("1", "20260310", "ACME", -5, None)))
    assert out.rows == [] and out.no_field == {"trades"}


def test_a_closing_row_without_a_key_does_not_pass_for_a_complete_year(conn):
    nightly(conn, export("20260101", "20260619", trade("", "20260310", "ACME", -5, "20")))
    assert years(conn)[2026][0] == "no_field"


def test_corporate_actions_that_close_or_swap():
    out = parse_export(export("20260101", "20260619", actions="".join([
        action("1", "20260401", "ACME.OLD", -300, conid="100"),
        action("2", "20260401", "ACME", 10, conid="200"),
        action("3", "20260501", "BETA", -10, "55", conid="300", action_id="A2", type="TC",
               proceeds="500"),
        action("4", "20260502", "SPIN", 3, conid="400", action_id="A3", type="SO"),
    ])))
    assert [(r.transaction_id, str(r.realized)) for r in out.rows] == [
        ("1", "0"), ("2", "0"), ("3", "55")]


def test_a_cash_merger_without_the_field_is_missing_not_zero(conn):
    nightly(conn, export("20260101", "20260619", trade("9", "20260310", "ACME", -5, "20"),
                         action("3", "20260501", "BETA", -10, None, conid="300", type="TC",
                                proceeds="500")))
    assert conn.execute("SELECT realized FROM realized_pnl WHERE symbol = 'BETA'").fetchone() == (None,)
    assert conn.execute("SELECT status, detail FROM realized_coverage WHERE year = 2026"
                        ).fetchone() == ("no_field", "corporate_actions")


# --- the years ------------------------------------------------------------------------------

def test_older_years_are_read_until_the_account_begins_then_nothing_more(conn):
    ibkr = nightly(conn, YTD, FakeIbkr({2025: Y2025}))
    assert ibkr.periods == [("20250101", "20251231")]      # 2025 began in June: no 2024
    assert years(conn) == {2025: ("ok", "2025-01-01", "2025-12-31"),
                           2026: ("ok", "2026-01-01", "2026-06-19")}
    before = conn.execute("SELECT * FROM realized_pnl ORDER BY 1").fetchall()
    assert nightly(conn, YTD, FakeIbkr({2025: Y2025}), "2026-06-21").periods == []
    assert conn.execute("SELECT * FROM realized_pnl ORDER BY 1").fetchall() == before
    assert len(before) == 2


def test_requests_keep_to_the_limits_of_ibkr(conn):
    ibkr = nightly(conn, YTD, FakeIbkr({2025: Y2025}))
    assert len(ibkr.waits) == 2 and min(ibkr.waits) >= 6.1    # at most 10 a minute


def test_first_days_of_january_complete_last_year_once(conn):
    nightly(conn, YTD, FakeIbkr({2025: Y2025}))
    nightly(conn, export("20260101", "20261230", trade("1", "20260310", "ACME", -5, "20"),
                         nav=[("20260102", 100)]), today="2026-12-31")
    full = export("20260101", "20261231", trade("1", "20260310", "ACME", -5, "20")
                  + trade("8", "20261231", "ACME", -1, "4"))
    # 1 January: the last statement may not exist yet, nothing is asked
    first = export("20260101", "20261230", trade("1", "20260310", "ACME", -5, "20"))
    assert nightly(conn, first, FakeIbkr({2026: full}), "2027-01-01").periods == []
    january = export("20270101", "20270101", nav=[("20270101", 130)])
    assert nightly(conn, january, FakeIbkr({2026: full}), "2027-01-02").periods == [
        ("20260101", "20261231")]
    assert years(conn)[2026] == ("ok", "2026-01-01", "2026-12-31")
    assert nightly(conn, january, FakeIbkr({2026: full}), "2027-01-03").periods == []
    assert conn.execute("SELECT COUNT(*) FROM realized_pnl WHERE date LIKE '2026%'").fetchone() == (2,)


@pytest.mark.parametrize("answer", [
    REFUSED,
    export("20250101", "20251231", trades_section=False),    # tonight's export had the section
    export("20260101", "20260619"),                          # other days than the ones asked for
    "<FlexQueryResponse><FlexStatements count='0'/></FlexQueryResponse>",
    "not xml",
    OSError("https://x/?t=SECRETTOKEN"),
])
def test_a_year_not_received_stays_missing_and_is_asked_again_another_day(conn, answer, caplog):
    caplog.set_level(logging.INFO)
    assert len(nightly(conn, YTD, FakeIbkr({2025: answer})).periods) == 1
    status, first, last = years(conn)[2025]
    # money on 2 January only suggests that 2025 existed: a refusal says it did not
    assert status in ("refused", "before_account") and first is None and last is None
    assert "SECRETTOKEN" not in caplog.text
    assert nightly(conn, YTD, FakeIbkr({2025: Y2025})).periods == []            # same day
    assert len(nightly(conn, YTD, FakeIbkr({2025: Y2025}), "2026-06-21").periods) == 1
    assert years(conn)[2025][0] == "ok"


def test_a_refusal_does_not_forget_what_was_read_of_the_year(conn):
    nightly(conn, YTD, FakeIbkr({2025: Y2025}))
    nightly(conn, export("20270101", "20270104"), FakeIbkr({}), "2027-01-05")
    assert years(conn)[2026] == ("refused", "2026-01-01", "2026-06-19")


def test_a_few_years_a_night_newest_first_and_a_leap_year_in_two(conn):
    full = {y: (lambda q, y=y: export(q, f"{y}0630" if q.endswith("0101") and y == 2024 else f"{y}1231",
                                      nav=[(f"{y}0102", 10)])) for y in range(2019, 2026)}
    ibkr = nightly(conn, YTD, FakeIbkr(full))
    assert ibkr.periods == [("20250101", "20251231"), ("20240101", "20240630"),
                            ("20240701", "20241231"), ("20230101", "20231231")]
    assert MAX_YEARS_PER_RUN == 3
    assert years(conn)[2024] == ("ok", "2024-01-01", "2024-12-31")
    missing_years(conn, d("2026-06-20"), dialect=DIALECT_SQLITE)
    assert years(conn)[2022][0] == "pending"                  # visible as missing already


def test_a_query_of_the_last_30_days_gets_the_rest_of_the_year(conn):
    xml = export("20260520", "20260619", nav=[("20260520", 100)])
    ibkr = nightly(conn, xml, FakeIbkr({2026: export("20260101", "20260619",
                                                     nav=[("20260212", 100)])}))
    assert ibkr.periods == [("20260101", "20260619")]
    assert years(conn) == {2026: ("ok", "2026-01-01", "2026-06-19")}
    later = export("20260521", "20260622", nav=[("20260521", 100)])
    assert nightly(conn, later, FakeIbkr({}), "2026-06-23").periods == []


def test_the_field_ticked_later_repairs_the_years(conn):
    without = export("20260101", "20260619", trade("1", "20260310", "ACME", -5, None),
                     nav=[("20260102", 100)])
    assert nightly(conn, without, FakeIbkr({2025: Y2025})).periods == []     # no use in asking
    assert years(conn) == {2025: ("pending", None, None), 2026: ("no_field", None, None)}
    nightly(conn, YTD, FakeIbkr({2025: Y2025}))
    assert {s for s, _, _ in years(conn).values()} == {"ok"}


def test_the_base_of_the_first_write_stays(conn):
    nightly(conn, YTD)
    nightly(conn, export("20260101", "20260619", trade("1", "20260310", "ACME", -5, "21", fx="0.8"),
                         nav=[("20260102", 100)], base="CHF"))
    assert conn.execute("SELECT realized, fx_rate, base_currency FROM realized_pnl").fetchone() == (
        21, 0.9, "EUR")


def _tries(conn, answer, days, xml=YTD):
    """How many times 2025 is asked for on these days."""
    return [len(nightly(conn, xml, FakeIbkr({2025: answer}), day).periods) for day in days]


@pytest.mark.parametrize("answer", [REFUSED, export("20250101", "20251231", trades_section=False)])
def test_after_three_refusals_a_year_is_asked_for_once_a_month(conn, answer):
    days = ["2026-06-20", "2026-06-21", "2026-06-22", "2026-06-23", "2026-07-21", "2026-07-22",
            "2026-07-23"]
    assert _tries(conn, answer, days) == [1, 1, 1, 0, 0, 1, 0]


def test_an_ibkr_or_network_fault_is_no_refusal(conn):
    days = [f"2026-06-{d}" for d in range(20, 26)]
    assert _tries(conn, OSError("down"), days) == [1] * 6
    assert _tries(conn, REFUSED.replace("1003", "1018"), ["2026-06-26"]) == [1]
    assert conn.execute("SELECT refusals FROM realized_coverage WHERE year = 2025").fetchone() == (0,)


def test_a_late_last_statement_of_december_is_asked_for_every_day(conn):
    nightly(conn, YTD, FakeIbkr({2025: Y2025}))
    january = export("20270101", "20270104")
    asked = [("20260101", "20261231")]
    for day in range(5, 11):
        assert nightly(conn, january, FakeIbkr({}), f"2027-01-{day:02}").periods == asked


def test_a_refused_year_with_known_activity_is_not_before_the_account(conn):
    conn.execute("INSERT INTO net_worth_snapshots (snapshot_date, net_worth) VALUES ('2025-05-05', 5)")
    nightly(conn, YTD)
    assert years(conn)[2025][0] == "refused"


def test_older_activity_found_later_takes_back_that_the_year_was_before_the_account(conn):
    nightly(conn, YTD)
    assert years(conn)[2025][0] == "before_account"
    conn.execute("INSERT INTO net_worth_snapshots (snapshot_date, net_worth) VALUES ('2025-05-05', 5)")
    nightly(conn, YTD)
    assert years(conn)[2025][0] == "refused"


def _leap(first_half, second_half):
    """2024 with one answer for each half; `REFUSED` as in the real service at the request."""
    def send(url, params):
        half = first_half if (params.get("fd") or params["q"]) < "20240701" else second_half
        if "fd" not in params:
            return half
        if half == REFUSED or params["fd"][:4] != "2024":
            return REFUSED
        return ("<FlexStatementResponse><Status>Success</Status><ReferenceCode>" + params["fd"]
                + "</ReferenceCode><Url>https://flex.test/get</Url></FlexStatementResponse>")
    return send


def _read_2024(conn, first_half, second_half, known):
    conn.execute("INSERT INTO net_worth_snapshots (snapshot_date, net_worth) VALUES (?, 5)", (known,))
    for year in (2025, 2026):
        conn.execute("INSERT INTO realized_coverage (year, status, first_day, last_day) "
                     "VALUES (?, 'ok', ?, ?)", (year, f"{year}-01-01", f"{year}-12-31"))
    complete_years(conn, CONFIG, dialect=DIALECT_SQLITE, transport=_leap(first_half, second_half),
                   sleep=lambda s: None, today=d("2026-06-20"))
    return years(conn)[2024]


H1 = export("20240101", "20240630", trade("61", "20240310", "ACME", -1, "1"), nav=[("20240301", 5)])
H2 = export("20240701", "20241231", trade("62", "20240910", "ACME", -1, "2"), nav=[("20240901", 5)])


def test_a_leap_year_of_an_account_opened_in_its_second_half_is_complete(conn):
    assert _read_2024(conn, REFUSED, H2, "2024-09-01") == ("ok", "2024-01-01", "2024-12-31")


@pytest.mark.parametrize("answers, tx, days", [
    ((REFUSED, H2), "62", ("refused", "2024-07-01", "2024-12-31")),
    ((H1, REFUSED), "61", ("refused", "2024-01-01", "2024-06-30")),
])
def test_each_half_of_a_leap_year_is_kept_when_the_other_is_refused(conn, answers, tx, days):
    assert _read_2024(conn, *answers, "2024-03-01") == days
    assert conn.execute("SELECT transaction_id FROM realized_pnl").fetchall() == [(tx,)]


# --- sections the query does not have ---------------------------------------------------------

def test_without_the_trades_section_older_years_are_not_asked_for(conn):
    xml = export("20260101", "20260619", nav=[("20260102", 100)], trades_section=False)
    assert nightly(conn, xml, FakeIbkr({2025: Y2025})).periods == []
    assert conn.execute("SELECT status, detail FROM realized_coverage WHERE year = 2026"
                        ).fetchone() == ("no_section", "trades")


def test_without_the_corporate_actions_section_the_year_says_so_and_is_read_again_once(conn):
    sale = trade("1", "20260310", "ACME", -5, "20")
    old = Y2025.replace("<CorporateActions></CorporateActions>", "")
    without = export("20260101", "20260619", sale, nav=[("20260102", 100)], actions_section=False)
    detail = "SELECT year, status, detail FROM realized_coverage ORDER BY year"
    assert len(nightly(conn, without, FakeIbkr({2025: old})).periods) == 1
    assert conn.execute(detail).fetchall() == [(2025, "ok", "corporate_actions"),
                                               (2026, "ok", "corporate_actions")]
    assert nightly(conn, without, FakeIbkr({2025: old}), "2026-06-21").periods == []
    # the section is added, a refusal does not forget that the year has to be read again: last year is read again, and an answer without it now means "none"
    nightly(conn, YTD, FakeIbkr({}), "2026-06-21")
    assert conn.execute(detail).fetchall() == [(2025, "ok", "corporate_actions"), (2026, "ok", None)]
    assert len(nightly(conn, YTD, FakeIbkr({2025: old}), "2026-06-22").periods) == 1
    assert conn.execute(detail).fetchall() == [(2025, "ok", None), (2026, "ok", None)]
    assert nightly(conn, YTD, FakeIbkr({2025: old}), "2026-06-23").periods == []


# --- the nightly run --------------------------------------------------------------------------

def _run(monkeypatch, conn, xml, update=None):
    class Keep:
        def __enter__(self):
            return conn

        def __exit__(self, *exc):
            return False

    psycopg = types.ModuleType("psycopg")
    psycopg.connect = lambda dsn: Keep()
    monkeypatch.setitem(sys.modules, "psycopg", psycopg)
    monkeypatch.setattr(run_mod, "load_postgres_config",
                        lambda: types.SimpleNamespace(dsn=lambda: "postgresql://fake"))
    monkeypatch.setattr(run_mod, "load_ibkr_config", lambda: CONFIG)
    monkeypatch.setattr(run_mod, "fetch", lambda config: xml)
    monkeypatch.setattr(run_mod, "write_normalized",
                        lambda c, data, dialect: write_normalized(c, data, dialect=DIALECT_SQLITE))
    if update:
        monkeypatch.setattr(run_mod, "update_realized", update)
    return run_mod.main([])


def test_the_nightly_run_stays_green_and_writes_the_same_when_this_step_fails(monkeypatch, caplog):
    xml = export("20260101", "20260619", trade("1", "20260310", "ACME", -5, "20"),
                 positions=position("20260619", "ACME"), nav=[("20260619", 120)])

    def fails(*a, **k):
        raise RuntimeError("t=SECRETTOKEN")

    def works(c, x, config):
        update_realized(c, x, config, dialect=DIALECT_SQLITE, transport=FakeIbkr({}),
                        sleep=lambda s: None, today=d("2026-06-20"))
    dumps = []
    for step in (fails, works):
        c = connect()
        assert _run(monkeypatch, c, xml, step) == 0
        dumps.append([c.execute(f"SELECT * FROM {t}").fetchall() for t in (
            "trades", "positions", "net_worth_snapshots", "corporate_actions", "transactions")])
        n = c.execute("SELECT COUNT(*) FROM realized_pnl").fetchone()[0]
        c.close()
    assert dumps[0] == dumps[1] and n == 1
    assert "SECRETTOKEN" not in caplog.text


def test_a_database_without_the_migration_only_warns(monkeypatch, caplog):
    c = connect()
    c.execute("DROP TABLE realized_pnl")
    c.execute("DROP TABLE realized_coverage")
    assert _run(monkeypatch, c, YTD) == 0
    assert "migrate" in caplog.text


def test_a_token_problem_stops_the_requests(conn):
    bad = REFUSED.replace("1003", "1012")
    ibkr = FakeIbkr({})
    ibkr.years = {}
    calls = []

    def send(url, params):
        calls.append(params)
        return bad
    write_normalized(conn, normalize(YTD), dialect=DIALECT_SQLITE)
    conn.execute("INSERT INTO net_worth_snapshots (snapshot_date, net_worth) VALUES ('2021-03-01', 5)")
    complete_years(conn, CONFIG, dialect=DIALECT_SQLITE, transport=send, sleep=ibkr.sleep,
                   today=d("2026-06-20"))
    assert len(calls) == 1
