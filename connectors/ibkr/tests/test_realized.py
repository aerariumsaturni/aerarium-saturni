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
    export("20250101", "20251231", trades_section=False),
    export("20260101", "20260619"),                          # other days than the ones asked for
    "<FlexQueryResponse><FlexStatements count='0'/></FlexQueryResponse>",
    "not xml",
    OSError("https://x/?t=SECRETTOKEN"),
])
def test_a_year_not_received_stays_missing_and_is_asked_again_another_day(conn, answer, caplog):
    caplog.set_level(logging.INFO)
    assert len(nightly(conn, YTD, FakeIbkr({2025: answer})).periods) == 1
    status, first, last = years(conn)[2025]
    assert status in ("refused", "empty") and first is None and last is None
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
