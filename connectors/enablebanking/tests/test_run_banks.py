"""Runs per bank: which accounts are called, what is recorded before each call, and the name an
account is stored with. Invented banks; no network."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from connectors.enablebanking import quota, run
from connectors.enablebanking.db import DIALECT_SQLITE, write_normalized
from connectors.enablebanking.normalize import NormalizedData, aggiungi_conto, normalize_conto
from connectors.enablebanking.tests import paypal_fixture as pp
from connectors.enablebanking.tests.test_fetch_isolation import _good
from connectors.enablebanking.tests.test_retry import SequenceClient, _error
from core.joblock import REQUESTED_VAR

STATE = {"account_uids": ["r1", "r2", "e1", "old"],
         "banche": {"Revolut": {"paese": "IT", "account_uids": ["r1", "r2"]},
                    "Example Bank": {"paese": "IT", "account_uids": ["e1"]}}}


class LoggedClient(SequenceClient):
    """Keeps, for every call, what was already recorded when it was made."""

    def __init__(self, responses, rows):
        super().__init__(responses)
        self.rows, self.seen = rows, []

    def get(self, path, params=None):
        self.seen.append((path.split("/")[2], self.rows()))
        return super().get(path, params)


@pytest.fixture
def world(tmp_path, monkeypatch, accesses):
    path = tmp_path / "eb_session.json"
    path.write_text(json.dumps(STATE), encoding="utf-8")
    monkeypatch.setattr(run, "STATE_FILE", str(path))
    monkeypatch.delenv("ENABLEBANKING_BANKS_OFF", raising=False)
    monkeypatch.delenv(REQUESTED_VAR, raising=False)
    monkeypatch.setattr(run, "_load_dotenv", lambda: None)
    waits: list = []
    monkeypatch.setattr(run.time, "sleep", waits.append)

    class World:
        client = LoggedClient({u: _good(u) for u in STATE["account_uids"]}, accesses)
        written: list = []

        def called(self):
            return list(dict.fromkeys(uid for uid, _ in self.client.seen))

    w = World()
    w.waits, w.path, w.written = waits, path, []
    monkeypatch.setattr(run, "client", lambda: contextlib.nullcontext(w.client))

    class Cfg:
        def dsn(self):
            return "unused"

    import psycopg
    monkeypatch.setattr(run, "load_postgres_config", lambda: Cfg())
    monkeypatch.setattr(psycopg, "connect", lambda dsn: contextlib.nullcontext(object()))
    monkeypatch.setattr(run, "write_normalized", lambda conn, data, dialect: w.written.append(data)
                        or {"accounts": 1, "balances": 0, "transactions": 0, "anticamera": 0})
    return w


def test_a_full_run_records_each_bank_before_calling_it(world, accesses):
    assert run.main() == 0
    assert world.called() == ["r1", "r2", "e1", "old"]
    assert accesses() == [("revolut", "ingest"), ("example-bank", "ingest"), ("unassigned", "ingest")]
    slug = {"r1": "revolut", "r2": "revolut", "e1": "example-bank", "old": "unassigned"}
    for uid, recorded in world.client.seen:
        assert (slug[uid], "ingest") in recorded


def test_only_the_requested_bank_is_called(world, accesses):
    assert run.main(["--bank", "example-bank"]) == 0
    assert world.called() == ["e1"]
    assert accesses() == [("example-bank", "manual")]
    assert [a.institution for a in world.written[0].accounts] == ["Example Bank"]


@pytest.mark.parametrize("slug", ["nowhere-bank", "unassigned"])
def test_an_unknown_bank_calls_nobody(world, accesses, slug):
    assert run.main(["--bank", slug]) == 3
    assert world.called() == [] and accesses() == []


def test_a_bank_that_is_off_is_never_called(world, accesses, monkeypatch):
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "revolut")
    assert run.main() == 0
    assert world.called() == ["e1", "old"]
    assert "revolut" not in dict(accesses())
    world.client.seen.clear()
    assert run.main(["--bank", "revolut"]) == 0
    assert world.called() == []


def test_the_setting_matches_another_spelling_and_warns_about_no_match(world, monkeypatch, caplog):
    state = json.loads(json.dumps(STATE))
    state["banche"]["Buddybank"] = state["banche"].pop("Example Bank")
    world.path.write_text(json.dumps(state))
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "Buddy Bank")
    assert run.main() == 0
    assert world.called() == ["r1", "r2", "old"]
    assert "ENABLEBANKING_BANKS_OFF" not in caplog.text
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "Buddy Bank,mistyped")
    assert run.main() == 0
    (warning,) = [r for r in caplog.records if "ENABLEBANKING_BANKS_OFF" in r.getMessage()]
    assert warning.levelname == "WARNING" and "mistyped" not in caplog.text


def test_every_bank_off_is_a_clean_exit(world, accesses, monkeypatch):
    world.path.write_text(json.dumps({**STATE, "account_uids": ["r1", "r2", "e1"]}))
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "revolut,example-bank")
    assert run.main() == 0
    assert world.called() == [] and accesses() == [] and world.written == []


def test_the_ids_of_a_replaced_consent_are_not_called(world):
    state = json.loads(json.dumps(STATE))
    state["banche"]["Revolut"]["in_uscita"] = {"account_uids": ["old"],
                                               "valid_until": "2099-01-01T00:00:00Z"}
    world.path.write_text(json.dumps(state))
    assert run.main() == 0
    assert "old" not in world.called() and "e1" in world.called()


def test_one_shared_wait_and_one_retry_record_per_bank(world, accesses):
    for uid in ("r1", "r2", "e1"):
        ok = _good(uid)
        world.client.responses[uid] = {**ok, "details": [_error(400, "ASPSP_ERROR"), ok["details"]]}
    assert run.main() == 0
    assert world.waits == [run.RETRY_WAIT_SECONDS]
    assert [r for r in accesses() if r[1] == "retry"] == [("revolut", "retry"), ("example-bank", "retry")]
    retried = [rows for uid, rows in world.client.seen if uid == "r1"][1]
    assert ("revolut", "retry") in retried
    assert world.written[0].skipped_accounts == 0


# --------------------------------------------------------- when the access cannot be recorded

def _broken(monkeypatch, how):
    if how == "unreachable":
        def connect():
            raise OSError("no database")
    else:
        def connect():
            return sqlite3.connect(":memory:")     # migration 016 not applied
    monkeypatch.setattr(quota, "connect", connect)


@pytest.mark.parametrize("how", ["unreachable", "no table"])
def test_a_scheduled_run_goes_on_with_one_warning(world, monkeypatch, caplog, how):
    _broken(monkeypatch, how)
    assert run.main() == 0
    assert world.called() == ["r1", "r2", "e1", "old"]
    assert len([r for r in caplog.records if "not recorded" in r.getMessage()]) == 1


@pytest.mark.parametrize("how", ["unreachable", "no table"])
def test_no_record_no_call(world, monkeypatch, how):
    _broken(monkeypatch, how)
    assert run.main(["--bank", "revolut"]) == 3
    monkeypatch.setenv(REQUESTED_VAR, "1")         # a full run asked from the page
    assert run.main() == 3
    assert world.called() == []


def test_a_bank_that_cannot_be_recorded_is_skipped_and_the_data_kept(world, monkeypatch, capsys):
    real = quota.record

    def record(conn, bank, kind, at):
        if bank == "example-bank":
            raise quota.NotRecorded("no")
        real(conn, bank, kind, at)

    monkeypatch.setattr(quota, "record", record)
    monkeypatch.setenv(REQUESTED_VAR, "1")
    assert run.main() == 0
    assert world.called() == ["r1", "r2", "old"]
    assert len(world.written[0].accounts) == 3
    assert "PROVIDER_PARTIAL skipped=1 total=4 reasons=access not recorded x1" in capsys.readouterr().err


def test_no_record_no_retry(world, monkeypatch):
    world.client.responses["e1"] = {**_good("e1"), "details": _error(400, "ASPSP_ERROR")}
    real = quota.record

    def record(conn, bank, kind, at):
        if kind == "retry":
            raise quota.NotRecorded("no")
        real(conn, bank, kind, at)

    monkeypatch.setattr(quota, "record", record)
    assert run.main(["--bank", "example-bank"]) == 3        # its only account was skipped
    assert len(world.client.seen) == 1


def test_a_broken_session_file_is_a_plain_error(world):
    world.path.write_text("{half", encoding="utf-8")
    assert run.main() == 3
    assert world.called() == []


# ------------------------------------------------------------------------------- the stored name

def _details(ident="h-1", bic="UNCRITMM"):
    return {"identification_hash": ident, "currency": "EUR", "account_servicer": {"bic_fi": bic}}


TX = {"transactions": [{"entry_reference": "t1", "status": "BOOK", "credit_debit_indicator": "DBIT",
                        "booking_date": "2026-12-01",
                        "transaction_amount": {"amount": "5.00", "currency": "EUR"}}]}


def _conto(name=None, **kw):
    return normalize_conto(_details(**kw), {"balances": []}, TX, date(2026, 12, 22), institution=name)


def test_new_bank_keeps_its_own_name():
    assert _conto("Example Bank").accounts[0].institution == "Example Bank"
    assert _conto(None).accounts[0].institution == "Buddy Bank"          # old file: today's guess


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:")
    conn.executescript((Path(__file__).parent / "schema_sqlite.sql").read_text(encoding="utf-8"))
    yield conn
    conn.close()


def _write(db, conto):
    data = NormalizedData()
    aggiungi_conto(data, conto)
    write_normalized(db, data, dialect=DIALECT_SQLITE)
    return db.execute("SELECT id, name, institution FROM accounts").fetchall()


def test_an_existing_account_takes_the_name_without_changing_identity(db):
    before = _write(db, _conto(None))
    after = _write(db, _conto("Example Bank"))
    assert before == [(1, "h-1", "Buddy Bank")] and after == [(1, "h-1", "Example Bank")]
    assert db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1
    # an old id of the same account, tied to no bank, must not bring the guess back
    assert _write(db, _conto(None)) == after
    assert _write(db, _conto(None, bic="")) == after


@pytest.mark.parametrize("session_name, stored", [
    ("Buddy Bank", "Buddy Bank"), ("Buddybank", "Buddy Bank"), ("revolut", "Revolut")])
def test_the_names_in_use_today_do_not_change(db, session_name, stored):
    _write(db, _conto(None))                     # stored as Buddy Bank
    assert _write(db, _conto(session_name))[0][2] == stored


def test_a_named_revolut_replaces_a_wrong_guess(db):
    _write(db, _conto(None))
    assert _write(db, _conto("Revolut"))[0][2] == "Revolut"


@pytest.mark.parametrize("name", ["PayPal", "paypal", "PayPal Example Branch"])
def test_paypal_movements_never_reach_transactions(name):
    conto = normalize_conto(pp.details(), pp.balances(), pp.transactions(), date(2026, 12, 22),
                            institution=name)
    assert {a.institution for a in conto.accounts} == {"PayPal"}
    data = NormalizedData()
    aggiungi_conto(data, conto)
    assert data.anticamera and not data.transactions

