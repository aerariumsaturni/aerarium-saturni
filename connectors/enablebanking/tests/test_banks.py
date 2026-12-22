"""Bank names, slugs and records of the session file. Every bank is invented, except the three
whose stored names other modules look for."""

from __future__ import annotations

import json
import re

import pytest

from connectors.enablebanking import banks

RUN_INGESTION_SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")   # jobs/run_ingestion.py BANK_SLUG


def _state(**records) -> dict:
    uids = [u for r in records.values() for u in r.get("account_uids", [])]
    return {"account_uids": uids, "banche": records}


@pytest.mark.parametrize("name, expected", [
    ("Buddy Bank", "buddy-bank"), ("Revolut", "revolut"), ("Crédit Exemple & Cie", "credit-exemple-cie"),
    ("  Example--Bank ", "example-bank"), ("buddy-bank", "buddy-bank")])
def test_slug(name, expected):
    assert banks.slug(name) == expected


@pytest.mark.parametrize("name", ["Παράδειγμα", "銀行", "x" * 80, "Example " * 20, "-", ""])
def test_every_slug_is_accepted_by_the_ingestion_and_stable(name):
    slug = banks.slug(name)
    assert RUN_INGESTION_SLUG.fullmatch(slug)
    assert banks.slug(slug) == slug


def test_long_names_with_the_same_beginning_keep_different_slugs():
    assert banks.slug("Example Cooperative Bank of the Valley of North") != \
        banks.slug("Example Cooperative Bank of the Valley of South")


def test_bank_of_includes_the_ids_on_their_way_out():
    state = {"account_uids": ["old", "a1", "x"],
             "banche": {"Example Bank": {"account_uids": ["a1"], "in_uscita": {"account_uids": ["old"]}}}}
    assert banks.bank_of(state) == {"a1": "Example Bank", "old": "Example Bank"}
    assert banks.unassigned(state) == ["x"]


@pytest.mark.parametrize("state", [{}, {"account_uids": ["a"]}, {"account_uids": ["a"], "banche": None},
                                   {"account_uids": ["a"], "banche": {"X": None}}])
def test_old_or_odd_files(state):
    assert banks.bank_of(state) == {}
    assert banks.unassigned(state) == list(state.get("account_uids", []))


def test_same_bank_and_country_is_a_renewal_whatever_the_case():
    state = _state(Revolut={"paese": "IT", "account_uids": ["r"]})
    assert banks.place(state, "revolut", "it") == ("Revolut", "Revolut", "IT")
    # a record without a country (older file) is the same bank
    assert banks.place(_state(Revolut={"account_uids": ["r"]}), "Revolut", "IT")[0] == "Revolut"


def test_the_same_bank_in_a_second_country_gets_its_own_record_and_slug():
    state = _state(Revolut={"paese": "IT", "account_uids": ["r"]})
    key, aspsp, country = banks.place(state, "Revolut", "LT")
    assert (key, aspsp, country) == ("Revolut (LT)", "Revolut", "LT")
    state["banche"][key] = {"paese": "LT", "aspsp": aspsp, "account_uids": ["l"]}
    assert banks.slugs(state) == {"Revolut": "revolut", "Revolut (LT)": "revolut-lt"}
    # renewing it again, by country or by its own name, finds the same record
    assert banks.place(state, "Revolut", "LT") == (key, "Revolut", "LT")
    assert banks.place(state, "Revolut (LT)", "IT") == (key, "Revolut", "LT")
    assert banks.place(state, "Revolut", "IT")[0] == "Revolut"
    assert banks.country_of(state, "Revolut (LT)") == "LT"
    assert banks.country_of(state, "Example Bank") is None


def test_two_banks_with_the_same_slug_keep_different_slugs():
    state = _state(**{"Example Bank": {"paese": "IT", "account_uids": ["a"]}})
    key, aspsp, _ = banks.place(state, "Example-Bank", "IT")
    assert (key, aspsp) == ("Example-Bank (IT)", "Example-Bank")
    # a file written before this rule: the first keeps the plain slug, the order is the file's
    old = _state(**{"Example Bank": {}, "Example-Bank": {}, "EXAMPLE BANK": {}})
    assert list(banks.slugs(old).values()) == ["example-bank", "example-bank-2", "example-bank-3"]


def test_no_bank_can_take_the_name_of_the_unassigned_accounts():
    assert banks.slugs(_state(Unassigned={}))["Unassigned"] != banks.UNASSIGNED
    assert banks.slug(banks.place({}, "Unassigned", "IT")[0]) != banks.UNASSIGNED


@pytest.mark.parametrize("name, stored", [
    ("revolut", "Revolut"), ("Buddybank", "Buddy Bank"), ("PAYPAL", "PayPal"),
    ("Example Bank", "Example Bank"), ("Revolut (LT)", "Revolut (LT)")])
def test_names_other_modules_look_for_keep_their_spelling(name, stored):
    assert banks.display_name(name) == stored


@pytest.mark.parametrize("record, entry", [
    ("Buddybank", "Buddy Bank"), ("Buddybank", "buddy-bank"), ("Buddybank", "buddybank"),
    ("Buddy Bank", "buddybank"), ("Buddy Bank", " BUDDY BANK "), ("Buddy Bank", "buddy-bank"),
    ("Example Bank", "example bank"), ("Example Bank", "example-bank")])
def test_switched_off_whatever_the_spelling(monkeypatch, record, entry):
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", f"{entry},")
    state = _state(**{record: {}, "Revolut": {}})
    assert banks.switched_off(state) == {record} and banks.unknown_off(state) == 0


def test_switched_off_follows_the_slugs_of_the_file(monkeypatch):
    state = _state(**{"Example Bank": {}, "Example-Bank": {}})
    for entry, off in (("example-bank", "Example Bank"), ("example-bank-2", "Example-Bank"),
                       ("Example-Bank", "Example-Bank")):
        monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", entry)
        assert banks.switched_off(state) == {off}


def test_switched_off_nothing_unassigned_and_unknown(monkeypatch):
    monkeypatch.delenv("ENABLEBANKING_BANKS_OFF", raising=False)
    state = _state(Revolut={})
    assert banks.switched_off(state) == set()
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "unassigned,nowhere")
    assert banks.switched_off(state) == {None}         # None: the accounts tied to no bank
    assert banks.unknown_off(state) == 1


def test_another_spelling_of_a_known_bank_is_a_renewal():
    state = _state(**{"Buddy Bank": {"paese": "IT", "account_uids": ["b"]}})
    assert banks.place(state, "Buddybank", "IT") == ("Buddy Bank", "Buddybank", "IT")
    state["banche"]["Buddy Bank"]["aspsp"] = "Buddybank"
    assert banks.place(state, "Buddy Bank", "IT") == ("Buddy Bank", "Buddybank", "IT")
    assert banks.country_of(state, "buddybank") == "IT"
    # the kept name does not turn a second country into a renewal of the first
    assert banks.place(state, "Buddy Bank", "DE")[0] == "Buddy Bank (DE)"
    assert banks.place({}, "Buddybank", "IT") == ("Buddy Bank", "Buddybank", "IT")


def test_place_does_not_change_the_state():
    state = _state(Revolut={"paese": "IT", "account_uids": ["r"]})
    before = json.dumps(state)
    banks.place(state, "Revolut", "LT")
    assert json.dumps(state) == before


# ------------------------------------------------------------- switching from the page

def test_off_after_rewrites_only_what_was_asked(monkeypatch):
    state = _state(**{"Example Bank": {"account_uids": ["a"]}, "Other Bank": {"account_uids": ["b"]}})
    monkeypatch.setenv(banks.BANKS_OFF, "Example Bank, not-connected-yet, unassigned")
    assert banks.off_after(state, "other-bank", True) == [
        "example-bank", "other-bank", "unassigned", "not-connected-yet"]
    assert banks.off_after(state, "example-bank", False) == ["unassigned", "not-connected-yet"]
    assert banks.off_after(state, banks.UNASSIGNED, False) == ["example-bank", "not-connected-yet"]


def test_active_leaves_out_banks_off(monkeypatch):
    state = _state(**{"Example Bank": {"account_uids": ["a"]}, "Other Bank": {"account_uids": ["b"]}})
    state["account_uids"] += ["loose"]
    monkeypatch.delenv(banks.BANKS_OFF, raising=False)
    assert banks.active(state) == ["example-bank", "other-bank", "unassigned"]
    monkeypatch.setenv(banks.BANKS_OFF, "other-bank,unassigned")
    assert banks.active(state) == ["example-bank"]
    assert banks.active({}) == []
