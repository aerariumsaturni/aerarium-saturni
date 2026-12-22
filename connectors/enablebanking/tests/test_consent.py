"""Starting and completing a consent as functions, shared by the terminal and the settings page.
Every call to Enable Banking is faked."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone

import httpx
import pytest

from connectors.enablebanking import banks, consenso, consent, link, quota
from core import i18n

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
SECRET = "Mario Rossi IBAN session-xyz"
OTHERS = {
    "Buddy Bank": {"paese": "IT", "session_id": "s-b", "account_uids": ["b1"],
                   "valid_until": "2027-03-24T10:00:00Z", "note": {"kept": [1, 2]}},
    "PayPal": {"paese": "IT", "session_id": "s-p", "account_uids": ["p1"],
               "valid_until": "2027-04-25T10:00:00Z"}}
STATE = {"account_uids": ["r1", "b1", "p1"],
         "banche": {"Revolut": {"paese": "IT", "session_id": "s-r", "account_uids": ["r1"],
                                "valid_until": "2026-12-24T10:00:00Z"}, **OTHERS}}


class Resp:
    def __init__(self, status, payload=None):
        self.status_code, self.payload, self.text = status, payload, SECRET

    def json(self):
        if self.payload is None:
            raise ValueError(SECRET)
        return self.payload


class Bank:
    """Answers by path; records the calls."""

    def __init__(self):
        self.calls: list = []
        self.answers = {
            "/aspsps": Resp(200, {"aspsps": [{"name": "Example Bank", "country": "IT", "logo": "x"},
                                             {"name": "Revolut", "country": "IT"}]}),
            "/application": Resp(200, {"redirect_urls": ["https://localhost:8443/callback"]}),
            "/auth": Resp(200, {"url": "https://bank.example/approve"}),
            "/sessions": Resp(200, {"session_id": "new", "accounts": [{"uid": "n1"}, {"uid": "n2"}],
                                    "access": {"valid_until": "2027-03-22T12:00:00Z"}})}

    def _answer(self, method, path, body):
        self.calls.append((method, path, body))
        answer = self.answers.get(path, Resp(200, {"balances": []}))
        if isinstance(answer, Exception):
            raise answer
        return answer

    def get(self, path, params=None):
        return self._answer("GET", path, params)

    def post(self, path, json=None):
        return self._answer("POST", path, json)


@pytest.fixture
def bank(monkeypatch):
    fake = Bank()
    monkeypatch.setattr(consent, "client", lambda: contextlib.nullcontext(fake))
    return fake


@pytest.fixture
def conn():
    c = quota.connect()
    yield c
    c.close()


def _file(tmp_path, state=STATE):
    path = tmp_path / "eb_session.json"
    path.write_text(json.dumps(state), encoding="utf-8")
    return path


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------ start

def test_start_sends_the_state_and_the_redirect(bank, accesses):
    started = consent.start("example bank", "IT", "https://my.example/callback", "state-1", days=30)
    assert started.url == "https://bank.example/approve" and started.state == "state-1"
    body = bank.calls[-1][2]
    assert body["aspsp"] == {"name": "Example Bank", "country": "IT"}
    assert (body["state"], body["redirect_url"]) == ("state-1", "https://my.example/callback")
    assert body["access"]["valid_until"] == started.valid_until
    assert accesses() == []


@pytest.mark.parametrize("name, days", [("Revolut", 90), ("PayPal", 180)])
def test_start_asks_for_the_days_of_the_bank(bank, name, days):
    bank.answers["/aspsps"] = Resp(200, {"aspsps": [{"name": name, "country": "IT"}]})
    until = datetime.fromisoformat(consent.start(name, "IT", "u", "s").valid_until.replace("Z", "+00:00"))
    assert abs((until - datetime.now(timezone.utc)).total_seconds() - days * 86400) < 60


def test_start_understands_the_name_of_a_second_country(bank):
    bank.answers["/aspsps"] = Resp(200, {"aspsps": [{"name": "Revolut", "country": "LT"}]})
    consent.start("Revolut (LT)", "IT", "u", "s")
    assert bank.calls[-1][2]["aspsp"] == {"name": "Revolut", "country": "LT"}


def test_lists_are_not_accesses(bank, accesses):
    assert consent.list_banks("it") == [{"name": "Example Bank", "country": "IT"},
                                        {"name": "Revolut", "country": "IT"}]
    assert bank.calls[0][2] == {"country": "IT"}
    assert consent.redirect_urls() == ["https://localhost:8443/callback"]
    assert accesses() == []


# ----------------------------------------------------------------------------------- errors

def test_denied_and_unknown_bank_raise_consent_error(bank, conn, tmp_path, accesses):
    path = _file(tmp_path)
    before = path.read_bytes()
    with pytest.raises(consent.ConsentError) as unknown:
        consent.start("Nowhere Bank", "IT", "u", "s")
    assert unknown.value.code == "bank_unknown"
    with pytest.raises(consent.ConsentError) as denied:
        consent.complete("https://localhost:8443/callback?error=access_denied&state=s",
                         "Revolut", "IT", path, conn, NOW)
    assert denied.value.code == "denied"
    assert path.read_bytes() == before and accesses() == []
    assert not list(tmp_path.glob("*.bak.json"))


@pytest.mark.parametrize("path, status, error, code", [
    ("/auth", 422, "REDIRECT_URI_NOT_ALLOWED", "redirect_not_allowed"),
    ("/auth", 400, "ASPSP_ERROR", "service"),
    ("/sessions", 422, "WRONG_AUTHORIZATION_CODE", "expired_state"),
    ("/sessions", 422, "EXPIRED_AUTHORIZATION_CODE", "expired_state"),
    ("/sessions", 422, "ALREADY_AUTHORIZED", "expired_state"),
    ("/sessions", 403, "ACCESS_DENIED", "denied"),
    ("/sessions", 422, "NO_ACCOUNTS_ADDED", "no_accounts"),
    ("/sessions", 500, None, "service"),
    ("/sessions", 422, SECRET, "service")])
def test_provider_errors_become_codes_without_their_text(bank, conn, tmp_path, path, status, error, code):
    file = _file(tmp_path)
    before = file.read_bytes()
    bank.answers[path] = Resp(status, {"error": error, "message": SECRET})
    with pytest.raises(consent.ConsentError) as caught:
        if path == "/auth":
            consent.start("Revolut", "IT", "u", "s")
        else:
            consent.complete("the-code", "Revolut", "IT", file, conn, NOW)
    assert caught.value.code == code
    assert SECRET not in str(caught.value) + repr(caught.value) + consent.describe(caught.value)
    assert caught.value.__context__ is None or caught.value.__suppress_context__   # no traceback text
    assert file.read_bytes() == before


@pytest.mark.parametrize("answer", [httpx.ConnectError(SECRET), Resp(200, None), Resp(200, []),
                                    Resp(200, {"accounts": "odd"})])
def test_no_answer_or_an_odd_one_is_a_plain_error(bank, conn, tmp_path, answer):
    file = _file(tmp_path)
    before = file.read_bytes()
    bank.answers["/sessions"] = answer
    with pytest.raises(consent.ConsentError) as caught:
        consent.complete("the-code", "Revolut", "IT", file, conn, NOW)
    assert caught.value.code in ("service", "no_accounts") and SECRET not in str(caught.value)
    assert file.read_bytes() == before


def test_missing_configuration_is_a_consent_error(monkeypatch):
    def client():
        raise RuntimeError(SECRET)

    monkeypatch.setattr(consent, "client", client)
    with pytest.raises(consent.ConsentError) as caught:
        consent.redirect_urls()
    assert (caught.value.code, caught.value.detail) == ("service", "NOT_CONFIGURED")


def test_no_accounts_writes_nothing(bank, conn, tmp_path):
    file = _file(tmp_path)
    before = file.read_bytes()
    bank.answers["/sessions"] = Resp(200, {"session_id": "new", "accounts": []})
    with pytest.raises(consent.ConsentError) as caught:
        consent.complete("the-code", "Revolut", "IT", file, conn, NOW)
    assert caught.value.code == "no_accounts" and file.read_bytes() == before


@pytest.mark.parametrize("code", ["", "https://localhost:8443/callback?state=s"])
def test_an_address_without_a_code_calls_nobody(bank, conn, tmp_path, code):
    with pytest.raises(consent.ConsentError) as caught:
        consent.complete(code, "Revolut", "IT", _file(tmp_path), conn, NOW)
    assert caught.value.code == "expired_state" and bank.calls == []


def test_a_corrupt_session_file_is_not_overwritten_and_the_code_not_spent(bank, conn, tmp_path):
    file = tmp_path / "eb_session.json"
    file.write_text("{half", encoding="utf-8")
    with pytest.raises(consent.ConsentError) as caught:
        consent.complete("the-code", "Revolut", "IT", file, conn, NOW)
    assert caught.value.code == "service" and file.read_text() == "{half" and bank.calls == []


@pytest.mark.parametrize("lang", ["en", "it"])
def test_every_code_has_a_text(monkeypatch, lang):
    monkeypatch.setenv("APP_LANGUAGE", lang)
    for code in ("denied", "expired_state", "bank_unknown", "redirect_not_allowed", "no_accounts",
                 "credentials", "service"):
        assert i18n.t(f"enablebanking.consent.error.{code}", lang) != f"enablebanking.consent.error.{code}"
        assert "enablebanking." not in consent.describe(consent.ConsentError(code))
    for detail in consent.OWN_DETAILS:
        assert "enablebanking." not in consent.describe(consent.ConsentError("service", detail))


# --------------------------------------------------------------------------------- complete

def test_renewing_one_bank_leaves_the_others_identical(bank, conn, tmp_path, accesses):
    path = _file(tmp_path)
    bank.answers["/accounts/r1/balances"] = Resp(401, {})
    done = consent.complete("the-code", "Revolut", "IT", path, conn, NOW)
    assert (done.bank, done.accounts, done.removed) == ("Revolut", 2, 1)
    assert done.valid_until == "2027-03-22T12:00:00Z"
    state = _load(path)
    assert json.dumps({k: state["banche"][k] for k in OTHERS}) == json.dumps(OTHERS)
    assert state["account_uids"] == ["b1", "p1", "n1", "n2"]
    assert accesses() == [("revolut", "consent")]
    assert [c[1] for c in bank.calls] == ["/sessions", "/accounts/r1/balances"]
    (backup,) = tmp_path.glob("eb_session.*.bak.json")
    assert _load(backup) == STATE


def test_renewing_in_an_old_file_without_banche(bank, conn, tmp_path, accesses):
    old = {"account_uids": ["u1", "u2"], "aspsp": {"name": "Buddy Bank", "country": "IT"},
           "_revolut_valid_until": "2026-12-24T10:00:00Z", "session_id": "s"}
    path = _file(tmp_path, old)
    consent.complete("the-code", "Revolut", "IT", path, conn, NOW)
    state = _load(path)
    assert state["account_uids"] == ["u1", "u2", "n1", "n2"]
    assert {k: v for k, v in state.items() if k not in ("account_uids", "banche")} == \
        {k: v for k, v in old.items() if k != "account_uids"}
    assert banks.unassigned(state) == ["u1", "u2"]
    assert accesses() == [("revolut", "consent")]


def test_connecting_a_bank_never_touches_accounts_tied_to_no_bank(bank, conn, tmp_path, accesses):
    path = _file(tmp_path, {"account_uids": ["buddy", "rev"]})
    for uid in ("buddy", "rev"):
        bank.answers[f"/accounts/{uid}/balances"] = Resp(401, {})
    done = consent.complete("the-code", "Example Bank", "IT", path, conn, NOW)
    assert done.removed == 0
    assert _load(path)["account_uids"] == ["buddy", "rev", "n1", "n2"]
    assert [c[1] for c in bank.calls] == ["/sessions"]
    assert accesses() == [("example-bank", "consent")]


def test_the_terminal_still_cleans_an_old_file_and_counts_it(bank, tmp_path, accesses):
    path = _file(tmp_path, {"account_uids": ["u1", "u2"]})
    bank.answers["/accounts/u1/balances"] = Resp(401, {})
    assert consenso.main(["completa", "--file", str(path), "--banca", "Revolut", "x"], oggi=NOW) == 0
    assert _load(path)["account_uids"] == ["u2", "n1", "n2"]
    assert accesses() == [("revolut", "consent"), ("unassigned", "consent")]


def test_a_renewal_leaves_the_expired_ids_of_another_bank(bank, conn, tmp_path):
    state = json.loads(json.dumps(STATE))
    state["account_uids"] += ["b0", "r0"]
    gone = {"valid_until": "2026-01-01T00:00:00Z"}
    state["banche"]["Buddy Bank"]["in_uscita"] = {"account_uids": ["b0"], **gone}
    state["banche"]["Revolut"]["in_uscita"] = {"account_uids": ["r0"], **gone}
    path = _file(tmp_path, state)
    done = consent.complete("the-code", "Revolut", "IT", path, conn, NOW)
    after = _load(path)
    assert after["banche"]["Buddy Bank"] == state["banche"]["Buddy Bank"]
    assert "b0" in after["account_uids"] and "r0" not in after["account_uids"]
    assert done.expired == 1


def test_replaced_ids_stay_with_their_bank_without_an_expiry(bank, tmp_path, capsys):
    state = json.loads(json.dumps(STATE))
    state["banche"]["Revolut"]["valid_until"] = None
    path = _file(tmp_path, state)
    assert consenso.main(["completa", "--file", str(path), "--banca", "Revolut", "x"], oggi=NOW) == 0
    after = _load(path)
    assert banks.bank_of(after)["r1"] == "Revolut" and banks.unassigned(after) == []
    assert "None" not in capsys.readouterr().out
    assert "r1" not in consenso.uids_attivi(after)


def test_the_catalogue_name_is_kept_and_found_again(bank, conn, tmp_path):
    bank.answers["/aspsps"] = Resp(200, {"aspsps": [{"name": "Buddybank", "country": "IT"}]})
    bank.answers["/sessions"] = Resp(200, {"session_id": "new", "accounts": [{"uid": "n1"}],
                                           "aspsp": {"name": "Buddybank", "country": "IT"}})
    path = _file(tmp_path)
    assert consent.complete("c", "buddy bank", "IT", path, conn, NOW).bank == "Buddy Bank"
    state = _load(path)
    assert state["banche"]["Buddy Bank"]["aspsp"] == "Buddybank" and len(state["banche"]) == 3
    consent.start("Buddy Bank", "IT", "u", "s")
    assert bank.calls[-1][2]["aspsp"]["name"] == "Buddybank"


def test_the_old_ids_of_another_bank_are_not_probed(bank, conn, tmp_path):
    state = json.loads(json.dumps(STATE))
    state["account_uids"].append("b0")
    state["banche"]["Buddy Bank"]["in_uscita"] = {"account_uids": ["b0"],
                                                  "valid_until": "2027-01-01T00:00:00Z"}
    consent.complete("the-code", "Example Bank", "IT", _file(tmp_path, state), conn, NOW)
    assert [c[1] for c in bank.calls] == ["/sessions"]


def test_a_new_bank_takes_the_spelling_of_enable_banking(bank, conn, tmp_path):
    bank.answers["/sessions"] = Resp(200, {"session_id": "new", "accounts": [{"uid": "n1"}],
                                           "aspsp": {"name": "Example Bank", "country": "IT"}})
    path = _file(tmp_path)
    assert consent.complete("the-code", "example bank", "IT", path, conn, NOW).bank == "Example Bank"
    assert "Example Bank" in _load(path)["banche"]


def test_a_second_country_is_added_next_to_the_first(bank, conn, tmp_path, accesses):
    path = _file(tmp_path)
    done = consent.complete("the-code", "Revolut", "LT", path, conn, NOW)
    state = _load(path)
    assert done.bank == "Revolut (LT)"
    assert state["banche"]["Revolut"] == STATE["banche"]["Revolut"]
    assert state["banche"]["Revolut (LT)"]["paese"] == "LT"
    assert accesses() == [("revolut-lt", "consent")]
    bank.answers["/sessions"] = Resp(200, {"session_id": "z", "accounts": [{"uid": "n9"}]})
    assert consent.complete("again", "Revolut (LT)", "IT", path, conn, NOW).bank == "Revolut (LT)"
    state = _load(path)
    assert state["banche"]["Revolut (LT)"]["paese"] == "LT" and len(state["banche"]) == 4


@pytest.mark.parametrize("broken", [sqlite3.connect(":memory:", check_same_thread=False), None])
def test_no_record_no_call(bank, tmp_path, broken):
    path = _file(tmp_path)
    before = path.read_bytes()
    with pytest.raises(consent.ConsentError) as caught:
        consent.complete("the-code", "Revolut", "IT", path, broken, NOW)
    assert (caught.value.code, caught.value.detail) == ("service", "NOT_RECORDED")
    assert bank.calls == [] and path.read_bytes() == before


def test_a_renewal_finished_meanwhile_is_not_lost(bank, conn, tmp_path):
    """The other renewal writes while this one is waiting for the bank."""
    path = _file(tmp_path)
    created = consent.create_session

    def slow(code):
        session = created(code)
        state = _load(path)
        state["account_uids"].append("b2")
        state["banche"]["Buddy Bank"]["account_uids"] = ["b2"]
        path.write_text(json.dumps(state), encoding="utf-8")
        return session

    consent.complete("the-code", "Revolut", "IT", path, conn, NOW, create=slow)
    state = _load(path)
    assert state["banche"]["Buddy Bank"]["account_uids"] == ["b2"]
    assert {"b2", "n1", "n2"} <= set(state["account_uids"])


def test_many_renewals_at_once_all_stay(bank, conn, tmp_path):
    path = _file(tmp_path)
    errors: list = []
    barrier = threading.Barrier(6, timeout=20)

    def renew(i):
        own = quota.connect()
        try:
            barrier.wait()
            consent.complete("c", f"Example Bank {i}", "IT", path, own, NOW, prune=False,
                             create=lambda _c: {"session_id": "s", "uids": [f"e{i}"], "valid_until": None})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            own.close()

    threads = [threading.Thread(target=renew, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    state = _load(path)
    assert set(state["account_uids"]) == {"r1", "b1", "p1", *(f"e{i}" for i in range(6))}
    assert len(state["banche"]) == 9
    # same second: every backup is there, and one of them is the file as it was
    backups = [_load(p) for p in tmp_path.glob("eb_session.*.bak.json")]
    assert len(backups) == 6 and STATE in backups


def test_a_failed_write_leaves_the_old_file(bank, conn, tmp_path, monkeypatch):
    path = _file(tmp_path)
    before = path.read_bytes()

    def boom(*_):
        raise OSError("disk full")

    monkeypatch.setattr(consenso.os, "replace", boom)
    with pytest.raises(consent.ConsentError) as caught:
        consent.complete("the-code", "Revolut", "IT", path, conn, NOW)
    assert caught.value.code == "service" and path.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))


# ---------------------------------------------------------------------------- terminal commands

def test_the_terminal_commands_use_the_functions(bank, tmp_path, monkeypatch, capsys, accesses):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    monkeypatch.setenv("ENABLEBANKING_REDIRECT_URL", "https://my.example/callback")
    path = _file(tmp_path)
    assert consenso.main(["rinnova", "--file", str(path), "--banca", "Revolut"], oggi=NOW) == 0
    assert bank.calls[-1][2]["redirect_url"] == "https://my.example/callback"
    assert consenso.main(["completa", "--file", str(path), "--banca", "Revolut", "x"], oggi=NOW) == 0
    out = capsys.readouterr().out
    assert "https://bank.example/approve" in out and "Consent Revolut renewed: 2 accounts" in out
    assert accesses() == [("revolut", "consent")]


def test_the_redirect_default(monkeypatch):
    monkeypatch.delenv("ENABLEBANKING_REDIRECT_URL", raising=False)
    assert consent.redirect_url() == "https://localhost:8443/callback"


def test_rinnova_takes_the_country_from_the_file(bank, tmp_path, capsys):
    state = {"account_uids": ["l"], "banche": {"Revolut": {"paese": "LT", "account_uids": ["l"]}}}
    bank.answers["/aspsps"] = Resp(200, {"aspsps": [{"name": "Revolut", "country": "LT"}]})
    path = _file(tmp_path, state)
    assert consenso.main(["rinnova", "--file", str(path), "--banca", "Revolut"], oggi=NOW) == 0
    assert bank.calls[-1][2]["aspsp"]["country"] == "LT"
    assert "--paese LT" in capsys.readouterr().out
    assert consenso.main(["completa", "--file", str(path), "--banca", "Revolut", "x"], oggi=NOW) == 0
    assert list(_load(path)["banche"]) == ["Revolut"]


def test_the_terminal_prints_a_text_for_an_error(bank, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    path = str(_file(tmp_path))
    assert consenso.main(["rinnova", "--file", path, "--banca", "Nowhere"], oggi=NOW) == 2
    bank.answers["/sessions"] = Resp(422, {"error": "WRONG_AUTHORIZATION_CODE", "message": SECRET})
    assert consenso.main(["completa", "--file", path, "--banca", "Revolut", "x"], oggi=NOW) == 2
    out = capsys.readouterr().out
    assert "`code=`" in out and SECRET not in out and "enablebanking." not in out


@pytest.mark.parametrize("argv", [["completa", "--banca", "Revolut", "x"], ["pulisci"]])
def test_the_terminal_calls_nobody_without_the_database(bank, tmp_path, monkeypatch, capsys, argv):
    def connect():
        raise OSError(SECRET)

    monkeypatch.setattr(quota, "connect", connect)
    path = _file(tmp_path)
    assert consenso.main([argv[0], "--file", str(path), *argv[1:]], oggi=NOW) == 2
    assert bank.calls == [] and SECRET not in capsys.readouterr().out


@pytest.mark.parametrize("fault", [PermissionError(13, SECRET), TimeoutError(SECRET)])
def test_an_unwritable_folder_or_a_busy_lock_is_a_plain_message(bank, tmp_path, monkeypatch, capsys,
                                                              fault):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    path = _file(tmp_path)
    before = path.read_bytes()

    def refuse(*_a, **_k):
        raise fault

    monkeypatch.setattr(consenso.filelock, "exclusive", refuse)
    monkeypatch.setattr(consenso, "_sonda_uid", lambda uid: 401)
    monkeypatch.setattr(link, "STATE_FILE", str(path))
    assert consenso.main(["pulisci", "--file", str(path)], oggi=NOW) == 2
    assert consenso.main(["completa", "--file", str(path), "--banca", "Revolut", "x"], oggi=NOW) == 2
    assert link.cmd_auth("Example Bank", "IT") == 2
    out = capsys.readouterr().out
    assert out.count("session file cannot be read or written") == 3 and SECRET not in out
    assert path.read_bytes() == before


def test_a_broken_file_is_a_plain_message(tmp_path, monkeypatch, capsys):
    path = tmp_path / "eb_session.json"
    path.write_text("{half", encoding="utf-8")
    monkeypatch.setattr(link, "STATE_FILE", str(path))
    assert consenso.main(["stato", "--file", str(path)], oggi=NOW) == 2
    assert link.cmd_session("x") == 2 and link.cmd_fetch() == 2
    assert "enablebanking." not in capsys.readouterr().out


def test_pulisci_waits_for_the_other_writer_then_says_so(bank, tmp_path, monkeypatch, capsys):
    path = _file(tmp_path)
    monkeypatch.setattr(consenso, "LOCK_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr(consenso, "_sonda_uid", lambda uid: 401)
    before = path.read_bytes()
    with consenso.blocca(path):
        assert consenso.main(["pulisci", "--file", str(path)], oggi=NOW) == 2
    assert path.read_bytes() == before and "enablebanking." not in capsys.readouterr().out


def test_pulisci_records_every_bank_it_probes(bank, tmp_path, accesses):
    state = {**STATE, "account_uids": [*STATE["account_uids"], "x"]}
    assert consenso.main(["pulisci", "--file", str(_file(tmp_path, state))], oggi=NOW) == 0
    assert accesses() == [("revolut", "manual"), ("buddy-bank", "manual"), ("paypal", "manual"),
                          ("unassigned", "manual")]


def test_link_fetch_and_session_are_recorded_and_lose_no_bank(bank, tmp_path, monkeypatch, accesses):
    path = _file(tmp_path)
    monkeypatch.setattr(link, "STATE_FILE", str(path))
    monkeypatch.setattr(link, "client", lambda: contextlib.nullcontext(bank))
    monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "paypal")
    assert link.cmd_auth("Example Bank", "IT") == 0
    assert link.cmd_session("the-code") == 0
    state = _load(path)
    assert set(state["account_uids"]) == {"r1", "b1", "p1", "n1", "n2"}
    assert state["banche"]["Example Bank"]["account_uids"] == ["n1", "n2"]
    assert accesses() == [("example-bank", "consent")]
    assert link.cmd_fetch() == 0
    assert accesses()[1:] == [("revolut", "manual"), ("buddy-bank", "manual"), ("example-bank", "manual")]
    assert not [c for c in bank.calls if c[1].startswith("/accounts/p1/")]


def test_link_fetch_calls_nobody_without_a_record(bank, tmp_path, monkeypatch):
    monkeypatch.setattr(link, "STATE_FILE", str(_file(tmp_path)))
    monkeypatch.setattr(link, "client", lambda: contextlib.nullcontext(bank))
    monkeypatch.setattr(quota, "connect", lambda: sqlite3.connect(":memory:"))
    assert link.cmd_fetch() == 2
    assert bank.calls == []


# ---------------------------------------------- the approval is saved before anything slow

def test_probes_that_hang_cost_neither_the_approval_nor_an_account(bank, conn, tmp_path, monkeypatch):
    """The code works once: what the bank gave is on disk before the old accounts are asked."""
    monkeypatch.setattr(consent, "PRUNE_SECONDS", 0.2)
    state = json.loads(json.dumps(STATE))
    state["account_uids"] += ["r2", "r3"]
    state["banche"]["Revolut"]["account_uids"] = ["r1", "r2", "r3"]
    path = _file(tmp_path, state)
    release, asked, saved = threading.Event(), [], []

    def probe(uid):
        asked.append(uid)
        saved.append(_load(path)["banche"]["Revolut"]["account_uids"])
        if uid == "r1":
            return 401
        release.wait(20)
        return 401
    started = time.monotonic()
    try:
        done = consent.complete("the-code", "Revolut", "IT", path, conn, NOW, probe=probe)
    finally:
        release.set()
    assert time.monotonic() - started < 5
    assert saved[0] == ["n1", "n2"]
    after = _load(path)
    assert asked == ["r1", "r2"] and done.removed == 1       # r3 was not even asked
    assert set(after["account_uids"]) == {"b1", "p1", "r2", "r3", "n1", "n2"}
    assert after["banche"]["Revolut"]["in_uscita"]["account_uids"] == ["r2", "r3"]
    (backup,) = tmp_path.glob("eb_session.*.bak.json")
    assert _load(backup) == state


def test_a_failed_second_write_keeps_the_approval(bank, conn, tmp_path, monkeypatch):
    path = _file(tmp_path)

    def full(*_a):
        raise OSError("disk full")

    def probe(uid):
        monkeypatch.setattr(consenso, "scrivi", full)
        return 401
    done = consent.complete("the-code", "Revolut", "IT", path, conn, NOW, probe=probe)
    assert (done.accounts, done.removed) == (2, 0)
    assert _load(path)["banche"]["Revolut"]["account_uids"] == ["n1", "n2"]


def test_a_renewal_finished_while_probing_is_kept(bank, conn, tmp_path):
    path = _file(tmp_path)

    def probe(uid):
        state = _load(path)
        state["banche"]["Revolut"]["account_uids"] = ["r1"]       # given back by a newer consent
        state["banche"]["Buddy Bank"]["session_id"] = "newer"
        path.write_text(json.dumps(state), encoding="utf-8")
        return 401
    consent.complete("the-code", "Revolut", "IT", path, conn, NOW, probe=probe)
    after = _load(path)
    assert "r1" in after["account_uids"] and after["banche"]["Buddy Bank"]["session_id"] == "newer"


@pytest.mark.parametrize("asked, named, ok", [
    ("Revolut", "Example Bank", False), ("Buddy Bank", "Buddybank", True), ("Revolut", None, True),
    ("Example Bank", " example  bank ", True), ("Revolut (LT)", "Revolut", True)])
def test_the_bank_that_answers_must_be_the_one_asked(bank, conn, tmp_path, asked, named, ok):
    path = _file(tmp_path)
    before = path.read_bytes()
    payload = {"session_id": "new", "accounts": [{"uid": "n1"}]}
    if named:
        payload["aspsp"] = {"name": named, "country": "IT"}
    bank.answers["/sessions"] = Resp(200, payload)
    if ok:
        assert consent.complete("the-code", asked, "IT", path, conn, NOW, prune=False).accounts == 1
        return
    with pytest.raises(consent.ConsentError) as caught:
        consent.complete("the-code", asked, "IT", path, conn, NOW)
    assert caught.value.code == "wrong_bank" and path.read_bytes() == before
    assert "enablebanking." not in consent.describe(caught.value)


# ------------------------------------------------------------------- the application's own keys

@pytest.mark.parametrize("status", [401, 403])
def test_an_application_id_or_key_that_is_not_accepted_says_so(bank, status):
    """No bank is involved in the list of banks: a refusal there is about the id or the key."""
    bank.answers["/aspsps"] = Resp(status, {"code": status, "message": SECRET})
    for ask in (lambda: consent.list_banks("IT"), lambda: consent.start("Revolut", "IT", "u", "s")):
        with pytest.raises(consent.ConsentError) as caught:
            ask()
        assert caught.value.code == "credentials" and SECRET not in str(caught.value)
