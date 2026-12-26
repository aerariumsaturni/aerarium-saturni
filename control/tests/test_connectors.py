"""The connectors page: the state of each row, on and off, update now. Every value is invented."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from control.tests.conftest import MORNING, NOW
from core import i18n, overrides

FIELDS = {"id", "provider", "bank", "country", "name", "logo", "kind", "state", "summary", "detail",
          "fix_steps", "technical", "last_update", "consent_from", "consent_until", "left_out", "accounts",
          "actions", "missing",
          "update_available_at", "request_id"}
PARTIAL = "PROVIDER_PARTIAL skipped={n} total=5 reasons={why} x{n}"


@pytest.fixture
def ibkr(page):
    page.enable("ibkr")
    page.monkeypatch.setenv("IBKR_FLEX_TOKEN", "invented-token-1")
    page.monkeypatch.setenv("IBKR_FLEX_QUERY_ID", "111")
    page.account("ibkr")
    return page


@pytest.fixture
def two_banks(page):
    page.enable("enablebanking")
    page.keys()
    page.session(Example_Bank={"accounts": 2}, Other_Bank={"accounts": 1})
    page.account("enablebanking", "Example Bank")
    page.account("enablebanking", "Example Bank")
    page.account("enablebanking", "Other Bank")
    return page


def bank_rows(page):
    return [row for row in page.rows().values() if row["bank"]]


def one(page, row_id):
    return page.rows()[row_id]


# ------------------------------------------------------------------------------ the list

def test_the_list_needs_a_login(browser):
    assert browser.get("/connectors").status_code == 401


def test_every_row_has_the_agreed_fields_and_ecb_is_not_one(page):
    rows = page.rows()
    assert set(rows) == {"ibkr", "enablebanking", "alpiancsv", "benchmark"}
    for row in rows.values():
        assert set(row) == FIELDS
        assert row["state"] == "off" and row["actions"][0] == "turn_on"
    assert rows["ibkr"]["logo"] == "interactive-brokers" and rows["alpiancsv"]["kind"] == "manual"


def test_one_row_per_bank(two_banks):
    two_banks.session(Buddy_Bank={"accounts": 2, "until": 60}, Example_Bank={})
    rows = two_banks.rows()
    assert "enablebanking" not in rows
    buddy = rows["bank:buddy-bank"]
    assert (buddy["bank"], buddy["country"], buddy["logo"]) == ("Buddy Bank", "IT", "buddy-bank")
    assert buddy["accounts"] == 2 and buddy["consent_until"].startswith("2027-02-20")
    assert rows["bank:example-bank"]["logo"] is None


# -------------------------------------------------------------------------- one per state

def test_works(ibkr):
    ibkr.run("ibkr")
    row = one(ibkr, "ibkr")
    assert (row["state"], row["summary"], row["fix_steps"], row["technical"]) == ("works", "Works", None, None)
    assert row["last_update"] == "2026-12-22T07:02:00+00:00" and row["accounts"] == 1
    assert row["actions"] == ["update", "manage", "turn_off"] and row["update_available_at"] is None


def test_off(ibkr):
    ibkr.enable()
    ibkr.run("ibkr", "failed", "ERROR [1012] Token has expired")
    row = one(ibkr, "ibkr")
    assert row["state"] == "off" and row["technical"] is None
    assert row["actions"] == ["turn_on", "manage"]


@pytest.mark.parametrize("lang, words", [("en", "allow personal use"), ("it", "consentono l'uso personale")])
def test_the_terms_of_a_source_are_told_where_it_is_turned_on(page, lang, words):
    page.monkeypatch.setenv("APP_LANGUAGE", lang)
    row = one(page, "benchmark")
    assert row["state"] == "off" and row["actions"][0] == "turn_on" and words in row["fix_steps"]
    [switch] = [s for s in page.browser.get("/settings?group=provider:benchmark").json()
                if s["key"] == "PROVIDER_BENCHMARK_ENABLED"]
    assert switch["value"] == "false" and words in switch["help"]
    assert one(page, "ibkr")["fix_steps"] is None


def test_setup_lists_the_missing_keys(page):
    page.enable("ibkr", "enablebanking")
    rows = page.rows()
    assert rows["ibkr"]["state"] == "setup"
    assert [m["key"] for m in rows["ibkr"]["missing"]] == ["IBKR_FLEX_TOKEN", "IBKR_FLEX_QUERY_ID"]
    assert rows["ibkr"]["missing"][0] == {
        "key": "IBKR_FLEX_TOKEN", "label": "Flex token", "secret": True, "upload": False,
        "help": rows["ibkr"]["missing"][0]["help"]}
    assert "Client Portal" in rows["ibkr"]["fix_steps"]
    eb = rows["enablebanking"]
    assert eb["state"] == "setup" and eb["actions"][0] == "connect"
    assert [(m["key"], m["upload"]) for m in eb["missing"]] == [
        ("ENABLEBANKING_APP_ID", False), ("ENABLEBANKING_PRIVATE_KEY_PATH", True)]
    page.keys()
    eb = one(page, "enablebanking")
    assert eb["state"] == "setup" and eb["missing"] == []        # still no bank


def test_attention_after_a_failure_with_the_page_s_own_steps(ibkr):
    ibkr.run("ibkr", "failed", "12:00 ERROR connectors.ibkr: Fetch IBKR fallito: [1012] Mario Rossi U1234567")
    ibkr.incident("ingest:ibkr")
    row = one(ibkr, "ibkr")
    assert row["state"] == "attention" and "expired" in row["summary"]
    assert "Manage" in row["fix_steps"] and ".env" not in row["fix_steps"]
    assert "[1012]" in row["technical"]
    assert "Rossi" not in str(row) and "U1234567" not in str(row)


def test_a_partial_run_that_worked_ends_the_attention(ibkr):
    ibkr.run("ibkr", "failed", "ERROR [1012]")
    ibkr.incident("ingest:ibkr")                       # stays open until the next nightly run
    ibkr.run("ibkr", at=NOW - timedelta(hours=1), job="ingest-partial")
    assert one(ibkr, "ibkr")["state"] == "works"


def test_attention_when_nothing_new_arrives(ibkr):
    ibkr.sql("UPDATE accounts SET ultimo_fetch = '2026-12-10'")
    ibkr.run("ibkr")
    row = one(ibkr, "ibkr")
    assert row["state"] == "attention" and "12 days" in row["summary"]


def test_a_temporary_error_is_attention_only_when_the_data_is_old(ibkr):
    ibkr.run("ibkr", "failed", "ERROR reasons=HTTP 503 x1")
    assert one(ibkr, "ibkr")["state"] == "works"
    ibkr.sql("UPDATE accounts SET ultimo_fetch = '2026-12-10'")
    row = one(ibkr, "ibkr")
    assert row["state"] == "attention" and "HTTP 503" in row["technical"]


def test_just_switched_on_is_not_attention(ibkr):
    ibkr.sql("DELETE FROM accounts")
    row = one(ibkr, "ibkr")
    assert row["state"] == "works" and "Dec 23, 2026 07:00" in row["detail"]


def test_an_unknown_incident_counts_until_a_later_run_works(ibkr):
    ibkr.sql("INSERT INTO incidents (key, title, detail, fix_steps, opened_at, last_seen_at) VALUES "
             "('limit:ibkr:daily', 'A limit was reached', 'd', 'f', ?, ?)", MORNING.isoformat(),
             MORNING.isoformat())
    assert one(ibkr, "ibkr")["summary"] == "A limit was reached"
    ibkr.run("ibkr", at=NOW - timedelta(hours=1), job="ingest-partial")
    assert one(ibkr, "ibkr")["state"] == "works"


def test_alpian_follows_its_newest_statement(page):
    page.enable("alpiancsv")
    assert one(page, "alpiancsv")["state"] == "setup"
    add = ("INSERT INTO manual_uploads (provider_id, received_at, origin, status, message, "
           "last_movement) VALUES ('alpiancsv', ?, 'upload', ?, 'Mario Rossi', ?)")
    page.sql(add, (NOW - timedelta(days=2)).isoformat(), "accepted", "2026-12-18")
    row = one(page, "alpiancsv")
    assert row["state"] == "works" and "Dec 18, 2026" in row["detail"]
    assert row["actions"] == ["upload", "manage", "turn_off"]
    assert row["last_update"] == "2026-12-20T12:00:00+00:00"
    page.sql(add, NOW.isoformat(), "rejected", None)
    row = one(page, "alpiancsv")
    assert row["state"] == "attention" and "Rossi" not in str(row)
    assert row["last_update"] == "2026-12-20T12:00:00+00:00"


# ----------------------------------------------------------------------------- the banks

def test_consent_expired_and_expiring(two_banks):
    two_banks.session(Example_Bank={"until": -2}, Other_Bank={"until": 3})
    rows = two_banks.rows()
    expired, expiring = rows["bank:example-bank"], rows["bank:other-bank"]
    assert expired["state"] == expiring["state"] == "attention"
    assert expired["actions"][0] == "renew" and "update" not in expired["actions"]
    assert "3 days" in expiring["summary"] and expiring["actions"][:2] == ["renew", "update"]
    assert "Renew" in expired["fix_steps"]


def test_a_renewal_ends_the_attention_of_its_bank_only(two_banks):
    """The incidents stay open until the monitor and the nightly run close them."""
    two_banks.run("enablebanking", "failed", "ERROR reasons=HTTP 403 x3", at=MORNING - timedelta(days=5))
    two_banks.sql("UPDATE accounts SET ultimo_fetch = '2026-12-16'")
    two_banks.session(Example_Bank={"updated": 0}, Other_Bank={"updated": 40})
    for key in ("consent:enablebanking:Example Bank", "stale:enablebanking:Example Bank",
                "ingest:enablebanking"):
        two_banks.incident(key)
    rows = two_banks.rows()
    assert rows["bank:example-bank"]["state"] == "works"
    assert "Update now" in rows["bank:example-bank"]["detail"]
    assert rows["bank:other-bank"]["state"] == "attention"


def test_a_renewal_during_a_run_is_not_blamed_for_that_run(two_banks):
    """The run had already read the old accounts when the approval arrived."""
    two_banks.run("enablebanking", "partial", PARTIAL.format(n=1, why="HTTP 401"), at=NOW, minutes=10)
    state = two_banks.session(Example_Bank={})
    state["banche"]["Example Bank"]["aggiornato"] = (NOW + timedelta(minutes=3)).isoformat()
    two_banks.file().write_text(json.dumps(state), encoding="utf-8")
    row = one(two_banks, "bank:example-bank")
    assert row["state"] == "works" and row["actions"][0] != "renew"


def test_a_failure_of_the_provider_blames_no_bank(two_banks):
    two_banks.run("enablebanking", "failed", "ERROR reasons=HTTP 403 x3")
    assert len(bank_rows(two_banks)) == 2
    for row in bank_rows(two_banks):
        assert row["state"] == "attention" and "does not say which bank" in row["detail"]


def test_a_run_for_one_bank_speaks_for_that_bank_only(two_banks):
    two_banks.run("enablebanking")
    two_banks.bank_run("example-bank", "failed", "ERROR reasons=HTTP 403 x2", NOW - timedelta(hours=1))
    rows = two_banks.rows()
    assert rows["bank:example-bank"]["state"] == "attention"
    assert rows["bank:example-bank"]["actions"][0] == "renew"
    assert "HTTP 403" in rows["bank:example-bank"]["technical"]
    assert rows["bank:other-bank"]["state"] == "works"
    # and a success of one bank says nothing about the other
    two_banks.run("enablebanking", "failed", "ERROR x", at=NOW - timedelta(minutes=50))
    two_banks.bank_run("other-bank", at=NOW - timedelta(minutes=30))
    rows = two_banks.rows()
    assert (rows["bank:example-bank"]["state"], rows["bank:other-bank"]["state"]) == ("attention", "works")


@pytest.mark.parametrize("why", ["HTTP 400 ASPSP_ERROR", "HTTP 429 ASPSP_RATE_LIMIT_EXCEEDED",
                                 "no answer"])
def test_accounts_skipped_for_a_temporary_error_are_not_attention(two_banks, why):
    two_banks.sql("UPDATE accounts SET ultimo_fetch = '2026-12-21' WHERE institution = 'Example Bank'")
    two_banks.run("enablebanking", "partial", PARTIAL.format(n=2, why=why))
    two_banks.incident("ingest:enablebanking")
    rows = two_banks.rows()
    assert rows["bank:example-bank"]["state"] == "works"
    assert "skipped 2 accounts" in rows["bank:example-bank"]["detail"]
    assert rows["bank:example-bank"]["last_update"] == "2026-12-21"     # only the day is known
    assert rows["bank:other-bank"]["detail"] is None                      # all its accounts came


def test_a_temporary_error_of_a_bank_with_one_account(two_banks):
    """Every account skipped is a failed run, not a partial one: the same thing for the user."""
    two_banks.run("enablebanking")
    two_banks.bank_run("other-bank", "failed", "ERROR reasons=HTTP 400 ASPSP_ERROR x1",
                       NOW - timedelta(hours=1))
    row = one(two_banks, "bank:other-bank")
    assert row["state"] == "works" and "skipped 1 account" in row["detail"]
    two_banks.sql("UPDATE accounts SET ultimo_fetch = '2026-12-10'")     # but not when data is old
    assert one(two_banks, "bank:other-bank")["state"] == "attention"


def test_skipped_accounts_that_cannot_be_tied_to_a_bank(two_banks):
    two_banks.run("enablebanking", at=MORNING)
    two_banks.run("enablebanking", "partial", PARTIAL.format(n=1, why="HTTP 403"),
                  at=NOW - timedelta(hours=1), job="ingest-partial")       # second run of the day
    for row in bank_rows(two_banks):
        assert row["state"] == "attention" and "does not say which bank" in row["detail"]


def test_stale_accounts_of_one_bank(two_banks):
    two_banks.sql("UPDATE accounts SET ultimo_fetch = '2026-12-15' WHERE institution = 'Other Bank'")
    two_banks.incident("stale:enablebanking:Other Bank")
    two_banks.run("enablebanking")
    rows = two_banks.rows()
    assert rows["bank:other-bank"]["state"] == "attention"
    assert rows["bank:example-bank"]["state"] == "works"


@pytest.fixture
def closed_account(two_banks):
    """Example Bank was renewed with two of its three accounts, and the ingest has run since."""
    two_banks.account("enablebanking", "Example Bank", days_ago=1)
    two_banks.sql("INSERT INTO balances (account_id, balance, currency, as_of_date) "
                  "VALUES (4, 12.5, 'USD', '2026-12-01')")
    two_banks.session(Example_Bank={"accounts": 2, "updated": 1}, Other_Bank={})
    return two_banks


def test_accounts_the_access_no_longer_covers(closed_account):
    assert one(closed_account, "bank:example-bank")["left_out"] == []       # no run since: not known
    closed_account.run("enablebanking")
    rows = closed_account.rows()
    row = rows["bank:example-bank"]
    assert row["state"] == "attention" and "1 account is not in the access" in row["summary"]
    assert row["left_out"] == [{"id": 4, "currency": "USD", "balance": 12.5, "date": "2026-12-01"}]
    assert rows["bank:other-bank"]["state"] == "works" and rows["bank:other-bank"]["left_out"] == []


def test_a_closed_account_stops_counting_and_keeps_its_history(closed_account):
    closed_account.run("enablebanking")
    close = lambda ids: closed_account.browser.post(  # noqa: E731
        "/connectors/bank:example-bank/closed", {"accounts": ids})
    assert close([1]).status_code == close([4, 1]).status_code == close([]).status_code == 409
    assert close(["4"]).status_code == close([True]).status_code == 400
    assert close([4]).status_code == 200
    row = one(closed_account, "bank:example-bank")
    assert row["state"] == "works" and row["left_out"] == []
    assert closed_account.sql("SELECT balance, balance_base, currency, as_of_date FROM balances") == [
        (12.5, None, "USD", "2026-12-01"), (0, 0, "USD", "2026-12-22")]
    assert closed_account.sql("SELECT ultimo_fetch FROM accounts WHERE id = 4") == [(None,)]


def test_closing_needs_a_login(browser):
    assert browser.post("/connectors/bank:x/closed", {"accounts": [1]}).status_code == 401


def test_an_account_older_than_the_fetch_dates_counts_only_with_a_balance(closed_account):
    closed_account.sql("UPDATE accounts SET ultimo_fetch = NULL WHERE id = 4")
    closed_account.run("enablebanking")
    assert len(one(closed_account, "bank:example-bank")["left_out"]) == 1
    closed_account.sql("UPDATE balances SET balance = 0")
    assert one(closed_account, "bank:example-bank")["state"] == "works"


def test_an_account_the_run_could_not_read_is_not_taken_for_closed(closed_account):
    closed_account.sql("UPDATE accounts SET ultimo_fetch = '2026-12-21' WHERE id = 2")
    closed_account.run("enablebanking", "partial", PARTIAL.format(n=1, why="HTTP 500"))
    assert one(closed_account, "bank:example-bank")["left_out"] == []


def test_the_day_of_the_renewal_tells_nothing(closed_account):
    """Account 4 was read in the morning under the old consent, account 2 was not read at all."""
    closed_account.session(Example_Bank={"accounts": 2, "updated": 0}, Other_Bank={})
    closed_account.sql("UPDATE accounts SET ultimo_fetch = '2026-12-22' WHERE id = 4")
    closed_account.sql("UPDATE accounts SET ultimo_fetch = '2026-12-21' WHERE id = 2")
    closed_account.run("enablebanking", "partial", PARTIAL.format(n=1, why="HTTP 500"),
                       at=NOW + timedelta(minutes=5))
    assert one(closed_account, "bank:example-bank")["left_out"] == []
    closed_account.now = NOW + timedelta(days=1)
    closed_account.sql("UPDATE accounts SET ultimo_fetch = '2026-12-23' WHERE id IN (1, 2)")
    closed_account.run("enablebanking", at=MORNING + timedelta(days=1))
    assert [a["id"] for a in one(closed_account, "bank:example-bank")["left_out"]] == [4]


def test_nothing_is_offered_while_old_accounts_tied_to_no_bank_are_read(closed_account):
    closed_account.session(loose=["uid-old"], Example_Bank={"accounts": 2, "updated": 1}, Other_Bank={})
    closed_account.run("enablebanking")
    assert one(closed_account, "bank:example-bank")["left_out"] == []


def test_one_account_stored_per_currency_counts_once(two_banks):
    """A currency that is empty now is part of an account that was read."""
    two_banks.session(Example_Bank={"accounts": 1}, Other_Bank={})
    two_banks.sql("UPDATE accounts SET name = 'p:EUR' WHERE id = 1")
    two_banks.sql("UPDATE accounts SET name = 'p:USD', ultimo_fetch = '2026-12-21' WHERE id = 2")
    two_banks.run("enablebanking")
    assert one(two_banks, "bank:example-bank")["left_out"] == []


def test_the_access_has_a_beginning_and_an_end(two_banks):
    row = one(two_banks, "bank:example-bank")
    assert (row["consent_from"][:10], row["consent_until"][:10]) == ("2026-11-22", "2027-02-20")


def test_accounts_tied_to_no_bank_have_one_row(two_banks):
    two_banks.session(loose=["uid-old-1", "uid-old-2"], Example_Bank={"accounts": 2})
    two_banks.run("enablebanking")
    row = one(two_banks, "bank:unassigned")
    assert row["name"] == "Banks connected earlier" and row["accounts"] == 2 and row["bank"] is None
    assert row["actions"] == ["update", "turn_off"] and "turn this off" in row["detail"]
    answer = two_banks.browser.post("/connectors/bank:unassigned/update")
    assert answer.status_code == 202
    assert two_banks.requests() == [(1, "ingest-provider", '{"provider":"enablebanking"}', "queued")]


def test_the_leftovers_can_be_switched_off_for_good(two_banks):
    """Every bank was renewed; the old ids stop answering and nobody needs them."""
    two_banks.session(loose=["uid-old-1"], Example_Bank={"accounts": 2}, Other_Bank={})
    two_banks.run("enablebanking", "partial", PARTIAL.format(n=1, why="HTTP 401"))
    rows = two_banks.rows()
    row = rows["bank:unassigned"]
    assert row["state"] == "attention" and "turn this off" in row["fix_steps"]
    assert {r["state"] for r in bank_rows(two_banks)} == {"works"}
    assert switch(two_banks, "bank:unassigned", False).status_code == 200
    row = one(two_banks, "bank:unassigned")
    assert row["state"] == "off" and row["actions"] == ["turn_on"] and row["fix_steps"] is None

    from connectors.enablebanking import consenso, run
    state = consenso.carica(two_banks.file())
    assert "uid-old-1" not in run._select(state, state["account_uids"], None)
    assert switch(two_banks, "bank:unassigned", True).status_code == 200
    assert one(two_banks, "bank:unassigned")["state"] == "attention"


def test_switching_the_leftovers_off_does_not_blame_the_only_bank_left(two_banks):
    """The last run skipped an old account; the bank that is still on got all of its own."""
    two_banks.session(loose=["uid-old-1"], Example_Bank={"accounts": 2})
    two_banks.run("enablebanking", "partial", PARTIAL.format(n=1, why="HTTP 401"))
    assert one(two_banks, "bank:example-bank")["state"] == "works"
    assert switch(two_banks, "bank:unassigned", False).status_code == 200
    row = one(two_banks, "bank:example-bank")
    assert row["state"] == "works" and "renew" not in row["actions"][:1]


def test_a_session_file_that_cannot_be_read(two_banks):
    two_banks.file().write_text("{", encoding="utf-8")
    row = one(two_banks, "enablebanking")
    assert row["state"] == "attention" and "update" not in row["actions"]


@pytest.mark.parametrize("lang", ["en", "it"])
def test_no_text_is_left_untranslated(two_banks, lang):
    two_banks.monkeypatch.setenv("APP_LANGUAGE", lang)
    two_banks.enable("enablebanking", "ibkr", "alpiancsv", "benchmark")
    two_banks.session(loose=["uid-old"], Example_Bank={"until": -1}, Other_Bank={"until": 0})
    two_banks.run("enablebanking", "failed", "ERROR x")
    text = two_banks.browser.get("/connectors").text
    assert "control." not in text and "{" not in text.replace('{"', "")
    assert not i18n.catalog_problems()


# --------------------------------------------------------------------------- on and off

def switch(page, row_id, on):
    return page.browser.post(f"/connectors/{row_id}/enabled", {"enabled": on})


def test_switch_a_provider(page):
    assert switch(page, "ibkr", True).json() == {"id": "ibkr", "enabled": True}
    assert one(page, "ibkr")["state"] == "setup"             # allowed without its keys
    switch(page, "ibkr", False)
    assert one(page, "ibkr")["state"] == "off"
    assert overrides.load()["PROVIDER_IBKR_ENABLED"] == "false"


def test_switch_one_bank(two_banks):
    switch(two_banks, "bank:example-bank", False)
    rows = two_banks.rows()
    assert (rows["bank:example-bank"]["state"], rows["bank:other-bank"]["state"]) == ("off", "works")
    assert overrides.load()["ENABLEBANKING_BANKS_OFF"] == "example-bank"
    switch(two_banks, "bank:other-bank", False)
    assert "PROVIDER_ENABLEBANKING_ENABLED" not in overrides.load()      # the provider stays on
    switch(two_banks, "bank:example-bank", True)
    switch(two_banks, "bank:other-bank", True)
    assert {r["state"] for r in bank_rows(two_banks)} == {"works"}


def test_switching_on_hides_the_value_of_the_env_file(two_banks):
    two_banks.monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "Example Bank,not-connected-yet")
    switch(two_banks, "bank:example-bank", True)
    assert overrides.load()["ENABLEBANKING_BANKS_OFF"] == "not-connected-yet"
    assert one(two_banks, "bank:example-bank")["state"] == "works"


def test_the_first_bank_switches_the_provider_on_and_nothing_else(two_banks):
    two_banks.enable()
    assert {r["state"] for r in bank_rows(two_banks)} == {"off"}
    switch(two_banks, "bank:example-bank", True)
    rows = two_banks.rows()
    assert (rows["bank:example-bank"]["state"], rows["bank:other-bank"]["state"]) == ("works", "off")


def test_a_source_left_out_of_the_ingestion_is_off_and_can_come_back(ibkr):
    ibkr.monkeypatch.setenv("INGESTION_SKIP", "ibkr,benchmark")
    assert one(ibkr, "ibkr")["state"] == "off"
    switch(ibkr, "ibkr", True)
    assert overrides.load()["INGESTION_SKIP"] == "benchmark"
    assert one(ibkr, "ibkr")["state"] == "works"


@pytest.mark.parametrize("row_id", ["ecb", "nope", "revolutcsv", "bank:nope", "bank:unassigned", "bank:"])
def test_only_the_rows_of_the_page_can_be_switched(two_banks, row_id):
    answer = switch(two_banks, row_id, False)
    assert answer.status_code == 404 and answer.json()["error"] == "unknown_connector"
    assert overrides.load() == {}


@pytest.mark.parametrize("body", [{}, {"enabled": "false"}, {"enabled": 1}, [], {"enabled": None}])
def test_enabled_must_be_true_or_false(page, body):
    assert page.browser.post("/connectors/ibkr/enabled", body).status_code == 400


# --------------------------------------------------------------------------- update now

def update(page, row_id="bank:example-bank"):
    return page.browser.post(f"/connectors/{row_id}/update")


def test_update_queues_one_bank(two_banks):
    answer = update(two_banks)
    assert answer.status_code == 202 and answer.json() == {"request_id": 1}
    assert two_banks.requests() == [(1, "ingest-bank", '{"bank":"example-bank"}', "queued")]
    rows = two_banks.rows()
    assert rows["bank:example-bank"]["request_id"] == 1 and rows["bank:other-bank"]["request_id"] is None


def test_second_click_returns_the_running_request(two_banks):
    first = update(two_banks).json()["request_id"]
    two_banks.sql("UPDATE job_requests SET status = 'running'")
    for minutes in (0, 1, 2):       # the run and its retry already used the bank's accesses
        two_banks.access("example-bank", "manual", NOW - timedelta(minutes=minutes))
    again = update(two_banks)
    assert again.status_code == 202 and again.json()["request_id"] == first
    assert len(two_banks.requests()) == 1


def test_update_is_refused_over_quota_with_the_time(two_banks):
    for hours in (5, 2):
        two_banks.access("example-bank", "ingest", NOW - timedelta(hours=hours))
    row = one(two_banks, "bank:example-bank")
    assert row["update_available_at"] == "2026-12-23T07:00:00+00:00" and "update" in row["actions"]
    assert one(two_banks, "bank:other-bank")["update_available_at"] is None
    answer = update(two_banks)
    assert answer.status_code == 409 and answer.json()["error"] == "over_quota"
    assert answer.json()["update_available_at"] == row["update_available_at"]
    assert "Dec 23, 2026 07:00" in answer.json()["message"]
    assert two_banks.requests() == []


def test_update_all_needs_room_at_every_bank_that_is_on(two_banks):
    two_banks.session(loose=["uid-old"], Example_Bank={}, Other_Bank={})
    for hours in (5, 2):
        two_banks.access("other-bank", "ingest", NOW - timedelta(hours=hours))
    assert update(two_banks, "bank:unassigned").status_code == 409
    switch(two_banks, "bank:other-bank", False)
    assert update(two_banks, "bank:unassigned").status_code == 202


def test_a_schedule_that_leaves_no_room_is_said_and_no_time_is_promised(two_banks):
    two_banks.monkeypatch.setenv("SCHEDULE_INGEST", "0 7,19 * * *")
    two_banks.access("example-bank", "ingest", MORNING)
    row = one(two_banks, "bank:example-bank")
    assert row["state"] == "works" and row["update_available_at"] is None
    assert "update" not in row["actions"] and "schedule" in row["detail"]
    assert "update" in one(two_banks, "bank:other-bank")["actions"]          # not called today
    answer = update(two_banks)
    assert answer.status_code == 409 and answer.json()["error"] == "no_room"
    assert set(answer.json()) == {"error", "message"} and two_banks.requests() == []


def test_the_other_sources_have_no_quota(ibkr):
    assert update(ibkr, "ibkr").status_code == 202
    assert ibkr.requests()[0][1:3] == ("ingest-provider", '{"provider":"ibkr"}')


def test_update_of_what_cannot_be_updated(two_banks):
    two_banks.session(Example_Bank={"until": -1}, Other_Bank={})
    assert update(two_banks).json()["error"] == "not_updatable"          # the consent has expired
    switch(two_banks, "bank:other-bank", False)
    assert update(two_banks, "bank:other-bank").json()["error"] == "connector_off"
    assert update(two_banks, "nope").status_code == 404
    two_banks.enable("ibkr", "enablebanking", "alpiancsv")
    assert update(two_banks, "ibkr").json()["error"] == "not_set_up"
    assert update(two_banks, "alpiancsv").json()["error"] == "not_updatable"
    assert two_banks.requests() == []


def test_request_outcome(two_banks):
    update(two_banks)
    assert two_banks.browser.get("/requests/1").json() == {"status": "queued", "detail": None}
    two_banks.sql("UPDATE job_requests SET status = 'partial', detail = 'Part was skipped.'")
    assert two_banks.browser.get("/requests/1").json() == {"status": "partial", "detail": "Part was skipped."}
    for wrong in ("2", "x", "-1", "9" * 30):
        assert two_banks.browser.get(f"/requests/{wrong}").status_code == 404


# -------------------------------------------------------------------- database not ready

def test_without_migration_016_the_page_still_opens(two_banks):
    two_banks.run("enablebanking")
    two_banks.sql("DROP TABLE job_requests")
    two_banks.sql("DROP TABLE bank_accesses")
    assert one(two_banks, "bank:example-bank")["state"] == "works"
    for answer in (update(two_banks), two_banks.browser.get("/requests/1"),
                   two_banks.browser.post("/banks/start", {"bank": "Example Bank", "country": "IT"})):
        assert answer.status_code == 503 and answer.json()["error"] == "database_update_needed"


def test_an_empty_database_still_opens_the_page(two_banks):
    for (table,) in two_banks.sql("SELECT name FROM sqlite_master WHERE type = 'table' "
                                  "AND name NOT LIKE 'sqlite_%'"):
        two_banks.sql(f"DROP TABLE {table}")
    assert one(two_banks, "bank:example-bank")["state"] == "works"


def test_database_down(two_banks, monkeypatch):
    from control import connectors

    def down():
        raise OSError("password=hunter2")
    monkeypatch.setattr(connectors, "connect", down)
    answer = two_banks.browser.get("/connectors")
    assert answer.status_code == 503 and answer.json()["error"] == "database_unavailable"
    assert switch(two_banks, "bank:example-bank", False).status_code == 200      # needs no database
    assert "hunter2" not in two_banks.browser.caplog.text
