"""Connecting a bank from the page. Enable Banking is a fake; every value is invented."""

from __future__ import annotations

import os
import stat
from datetime import timedelta

import pytest

from connectors.enablebanking import consent, consenso, run
from control.tests.conftest import NOW
from core import overrides

PASTE = "https://localhost:8443/callback"
HOST = "home.example" + ".ts.net"      # in two pieces: the leak check looks for real ones
AUTO = f"https://{HOST}/settings/connectors/callback"


class Bank:
    """Enable Banking's answers, and what was asked."""

    def __init__(self):
        self.calls, self.registered, self.fail = [], [PASTE], None
        self.uids = ["uid-new-1", "uid-new-2"]

    def __call__(self, method, path, **kwargs):
        self.calls.append((path, kwargs))
        if self.fail and self.fail[0] == path:
            raise consent.ConsentError(*self.fail[1:])
        if path == "/application":
            return {"name": "x", "redirect_urls": self.registered}
        if path == "/aspsps":
            return {"aspsps": [{"name": n, "country": kwargs["params"]["country"]}
                               for n in ("Example Bank", "Crédit Exemple", "Other Bank")]}
        if path == "/auth":
            return {"url": "https://bank.example/authorize?x=1"}
        return {"session_id": "session-secret", "accounts": [{"uid": u} for u in self.uids],
                "aspsp": {"name": "Example Bank", "country": "IT"},
                "access": {"valid_until": "2027-03-22T12:00:00Z"}}

    def paths(self):
        return [path for path, _ in self.calls]


@pytest.fixture
def bank(page, monkeypatch):
    page.enable("enablebanking")
    page.keys()
    page.session(Other_Bank={"accounts": 1})
    fake = Bank()
    monkeypatch.setattr(consent, "_call", fake)
    monkeypatch.setattr(consent, "probe_account", lambda uid: 200)
    page.bank = fake
    return page


def start(page, **body):
    return page.browser.post("/banks/start", {"bank": "Example Bank", "country": "IT", **body})


def pending(page) -> str:
    assert start(page).status_code == 200
    return page.bank.calls[-1][1]["json"]["state"]


def complete(page, url, **kwargs):
    """As the callback page does: the browser may hold no session."""
    page.browser.client.cookies.clear()
    return page.browser.post("/banks/complete", {"url": url}, **kwargs)


# ------------------------------------------------------------------------- the list of banks

def test_banks_are_searched_and_cached_for_a_day(bank):
    ask = lambda q="": bank.browser.get("/banks", params={"country": "it", "q": q})  # noqa: E731
    assert ask("credit").json() == [{"name": "Crédit Exemple", "country": "IT"}]
    assert len(ask().json()) == 3 and bank.bank.paths() == ["/aspsps"]
    bank.browser.clock.now += 11 * 3600
    assert ask().status_code == 200 and len(bank.bank.calls) == 1


def test_banks_needs_login_a_country_and_keys(bank, monkeypatch):
    for country in ("", "ITA", "1T", "../x"):
        answer = bank.browser.get("/banks", params={"country": country})
        assert answer.status_code == 422 and answer.json()["error"] == "bad_country"
    monkeypatch.delenv("ENABLEBANKING_APP_ID")
    answer = bank.browser.get("/banks", params={"country": "IT"})
    assert answer.status_code == 409 and answer.json()["error"] == "not_set_up"
    assert [m["key"] for m in answer.json()["missing"]] == ["ENABLEBANKING_APP_ID"]
    bank.browser.client.cookies.clear()
    assert bank.browser.get("/banks", params={"country": "IT"}).status_code == 401
    assert bank.bank.calls == []


# ----------------------------------------------------------------------------------- start

def test_start_with_the_address_to_paste(bank):
    assert start(bank).json() == {
        "url": "https://bank.example/authorize?x=1", "return": "paste", "redirect_url": PASTE,
        "redirect_registered": True, "suggested_redirect_url": None}
    assert bank.bank.calls[-1][1]["json"]["redirect_url"] == PASTE


def test_start_comes_back_by_itself_when_the_address_is_registered(bank, monkeypatch):
    monkeypatch.setenv("APP_BASE_URL", f"https://{HOST}/")
    answer = start(bank).json()
    assert (answer["return"], answer["suggested_redirect_url"]) == ("paste", AUTO)
    bank.bank.registered = [PASTE, AUTO]
    answer = start(bank).json()
    assert (answer["return"], answer["redirect_url"]) == ("automatic", AUTO)
    monkeypatch.setenv("APP_BASE_URL", f"http://{HOST}")       # not https
    assert start(bank).json()["return"] == "paste"


def test_start_with_no_registered_address_says_which_one_to_add(bank):
    bank.bank.registered = ["https://elsewhere.example/"]
    answer = start(bank).json()
    assert answer["url"] is None and not answer["redirect_registered"] and answer["redirect_url"] == PASTE
    assert "/auth" not in bank.bank.paths()
    bank.bank.registered, bank.bank.fail = [], ("/auth", "redirect_not_allowed", "REDIRECT_URI_NOT_ALLOWED")
    assert start(bank).json()["redirect_registered"] is False


def test_start_finds_the_country_of_a_bank_already_connected(bank):
    bank.session(Example_Bank={"country": "FR"})
    assert bank.browser.post("/banks/start", {"bank": "Example Bank"}).status_code == 200
    assert bank.bank.calls[-1][1]["json"]["aspsp"]["country"] == "FR"


@pytest.mark.parametrize("body, status, code", [
    ({"bank": "Nowhere Bank"}, 422, "bank_unknown"), ({"country": "Italy"}, 422, "bad_country"),
    ({"bank": ""}, 400, "bad_request"), ({"bank": "x" * 300}, 400, "bad_request"),
    ({"bank": 5}, 400, "bad_request")])
def test_start_refuses(bank, body, status, code):
    answer = start(bank, **body)
    assert (answer.status_code, answer.json()["error"]) == (status, code)


def test_start_goes_on_when_the_registered_list_cannot_be_read(bank, monkeypatch):
    monkeypatch.setenv("APP_BASE_URL", f"https://{HOST}")
    bank.bank.fail = ("/application", "service", "HTTP 500")
    assert start(bank).json() == {
        "url": "https://bank.example/authorize?x=1", "return": "paste", "redirect_url": PASTE,
        "redirect_registered": True, "suggested_redirect_url": None}


@pytest.mark.parametrize("base, expected", [
    ("https://dash.example/some/path?x=1#y", "https://dash.example"),
    ("HTTPS://user:pw" + "@" + "dash.example:8443/", "https://dash.example:8443"),
    ("https://[::1]:8443/x", "https://[::1]:8443"), ("https://dash.example:bad", None), ("https://", None)])
def test_the_callback_uses_only_scheme_and_host(monkeypatch, base, expected):
    from control import banks_api
    monkeypatch.setenv("APP_BASE_URL", base)
    assert banks_api._callback() == (expected and expected + "/settings/connectors/callback")


def test_an_address_that_is_not_https_is_not_given_to_the_browser(bank, monkeypatch):
    monkeypatch.setattr(consent, "_call", lambda m, p, **k: (
        {"url": "javascript:alert(1)"} if p == "/auth" else bank.bank(m, p, **k)))
    assert start(bank).status_code == 502


# -------------------------------------------------------------------------------- complete

def test_complete_connects_the_bank_and_keeps_the_others(bank):
    before = consenso.carica(bank.file())["banche"]["Other Bank"]
    answer = complete(bank, f"{PASTE}?state={pending(bank)}&code=abc")
    assert answer.status_code == 200
    assert answer.json() == {"bank": "Example Bank", "accounts": 2,
                             "consent_until": "2027-03-22T12:00:00+00:00"}
    after = consenso.carica(bank.file())["banche"]
    assert after["Other Bank"] == before and after["Example Bank"]["account_uids"] == bank.bank.uids
    assert bank.sql("SELECT bank, kind FROM bank_accesses") == [("example-bank", "consent")]
    assert bank.requests() == []                     # the page offers "Update now"
    if os.name == "posix":
        for path in bank.file().parent.glob("eb_session*.json"):
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert consenso.STATE_FILE.as_posix() == run.STATE_FILE


@pytest.mark.parametrize("provider_on", [True, False])
def test_a_bank_just_connected_is_on_and_the_others_do_not_change(bank, provider_on):
    if not provider_on:
        bank.enable()
    bank.monkeypatch.setenv("ENABLEBANKING_BANKS_OFF", "example-bank")
    complete(bank, f"{PASTE}?state={pending(bank)}&code=abc")
    overrides.apply()
    assert os.environ["PROVIDER_ENABLEBANKING_ENABLED"] == "true"
    assert os.environ["ENABLEBANKING_BANKS_OFF"] == ("" if provider_on else "other-bank")


def test_complete_with_denied_expired_reused_or_missing_state(bank):
    untouched = bank.file().read_bytes()

    def refused(url, code, status=409):
        answer = complete(bank, url)
        assert (answer.status_code, answer.json()["error"]) == (status, code), url
        assert set(answer.json()) == {"error", "message"}
        assert bank.file().read_bytes() == untouched
        assert "/sessions" not in bank.bank.paths()

    denied = pending(bank)
    refused(f"{PASTE}?state={denied}&error=access_denied&error_description=Mario+Rossi", "denied")
    refused(f"{PASTE}?state={denied}&code=abc", "expired_state")               # one attempt
    bank.browser.client.cookies.clear()
    bank.browser.post("/login", {"password": "correct horse 9"})
    late = pending(bank)
    bank.browser.clock.now += 15 * 60 + 1
    refused(f"{PASTE}?state={late}&code=abc", "expired_state")
    refused(f"{PASTE}?state=never-given&code=abc", "expired_state")
    refused(f"{PASTE}?state=never-given&error=access_denied", "expired_state")
    refused(f"{PASTE}?code=abc", "need_full_address", 422)
    assert bank.sql("SELECT COUNT(*) FROM bank_accesses") == [(0,)]
    assert "Rossi" not in bank.browser.caplog.text


def test_a_reloaded_callback_does_nothing(bank):
    url = f"{PASTE}?state={pending(bank)}&code=abc"
    assert complete(bank, url).status_code == 200
    again = complete(bank, url)
    assert again.status_code == 409 and again.json()["error"] == "expired_state"
    assert bank.bank.paths().count("/sessions") == 1


def test_the_state_is_gone_even_when_the_bank_fails(bank):
    url = f"{PASTE}?state={pending(bank)}&code=abc"
    bank.bank.fail = ("/sessions", "service", "ASPSP_ERROR")
    answer = complete(bank, url)
    assert answer.status_code == 502 and set(answer.json()) == {"error", "message"}
    bank.bank.fail = None
    assert complete(bank, url).json()["error"] == "expired_state"


@pytest.mark.parametrize("text", ["abc", "code=abc&state={state}", "?state={state}&code=abc", "",
                                  "localhost:8443/callback?state={state}&code=abc",
                                  "ftp://x/?state={state}&code=abc", "https://?state={state}&code=abc",
                                  "https://[x/?state={state}&code=abc",
                                  PASTE + "?state={state}&state=b&code=abc"])
def test_paste_requires_a_full_url(bank, text):
    state = pending(bank)
    answer = complete(bank, text.replace("{state}", state))
    assert answer.status_code == 422 and answer.json()["error"] == "need_full_address"
    assert complete(bank, f"{PASTE}?state={state}&code=abc").status_code == 200    # not used up


def test_complete_without_login_reveals_nothing_else(bank):
    state = pending(bank)
    bank.browser.client.cookies.clear()
    for path in ("/connectors", "/banks?country=IT", "/requests/1", "/settings"):
        assert bank.browser.get(path).status_code == 401
    for path in ("/banks/start", "/connectors/ibkr/update", "/uploads/alpian", "/uploads/enablebanking-key"):
        assert bank.browser.post(path, {}).status_code == 401
    url = f"{PASTE}?state={state}&code=abc"
    assert complete(bank, url, origin="https://evil.example").status_code == 403
    assert complete(bank, url, origin=None).status_code == 403
    assert set(complete(bank, url).json()) == {"bank", "accounts", "consent_until"}


def test_guesses_are_slowed_but_a_real_approval_still_gets_in(bank):
    state = pending(bank)
    codes = [complete(bank, f"{PASTE}?state=guess{n}&code=x").status_code for n in range(12)]
    assert codes == [409] * 10 + [429] * 2
    assert complete(bank, f"{PASTE}?state={state}&code=abc").status_code == 200
    bank.browser.clock.now += 61
    assert complete(bank, f"{PASTE}?state=guess&code=x").status_code == 409


def test_at_most_ten_approvals_wait(bank):
    states = [pending(bank) for _ in range(11)]
    assert complete(bank, f"{PASTE}?state={states[0]}&code=x").json()["error"] == "expired_state"
    assert complete(bank, f"{PASTE}?state={states[-1]}&code=x").status_code == 200


def test_a_reset_password_ends_the_approvals_in_progress(bank, settings_folder):
    from control.auth import remove_admin
    state = pending(bank)
    remove_admin(settings_folder)
    assert complete(bank, f"{PASTE}?state={state}&code=x").json()["error"] == "expired_state"


def test_nothing_is_called_when_the_access_cannot_be_recorded(bank):
    state = pending(bank)
    bank.sql("DROP TABLE bank_accesses")
    answer = complete(bank, f"{PASTE}?state={state}&code=abc")
    assert answer.status_code == 503 and answer.json()["error"] == "not_recorded"
    assert "/sessions" not in bank.bank.paths()


def test_a_renewal_keeps_the_page_honest(bank):
    """Expired this morning, renewed now: the bank works, and says it was not updated yet."""
    bank.session(Example_Bank={"until": -1})
    bank.run("enablebanking", "failed", "ERROR reasons=HTTP 401 x1", NOW - timedelta(hours=5))
    assert bank.rows()["bank:example-bank"]["state"] == "attention"
    url = f"{PASTE}?state={pending(bank)}&code=abc"
    bank.monkeypatch.setattr("control.worker.now", lambda: NOW)
    assert complete(bank, url).status_code == 200
    bank.browser.post("/login", {"password": "correct horse 9"})
    assert bank.rows()["bank:example-bank"]["state"] == "works"


def test_a_busy_service_does_not_use_up_the_approval(bank, monkeypatch):
    """Another task holds the only child: the bank was not called, so the same address works later."""
    from control import child
    monkeypatch.setattr(child, "WAIT_SECONDS", 0.05)
    url = f"{PASTE}?state={pending(bank)}&code=abc"
    slot = bank.child._one
    monkeypatch.setattr(bank.child, "_one", Taken())
    answer = complete(bank, url)
    assert answer.status_code == 503 and answer.json()["error"] == "busy"
    denied = complete(bank, f"{PASTE}?state=guess&code=abc")
    assert denied.json()["error"] == "expired_state"             # an invented one does not wait
    monkeypatch.setattr(bank.child, "_one", slot)
    bank.browser.clock.now += 14 * 60
    assert complete(bank, url).status_code == 200


class Taken:
    async def acquire(self):
        import asyncio
        await asyncio.sleep(60)


def test_the_wait_does_not_make_the_approval_last_longer(bank, monkeypatch):
    from control import child
    monkeypatch.setattr(child, "WAIT_SECONDS", 0.05)
    url = f"{PASTE}?state={pending(bank)}&code=abc"
    slot = bank.child._one
    monkeypatch.setattr(bank.child, "_one", Taken())
    bank.browser.clock.now += 14 * 60
    assert complete(bank, url).status_code == 503
    monkeypatch.setattr(bank.child, "_one", slot)
    bank.browser.clock.now += 61
    assert complete(bank, url).json()["error"] == "expired_state"


def test_two_callbacks_at_once_call_the_bank_once(bank):
    import asyncio
    from control.banks_api import Banks
    from control.errors import ApiError
    service = Banks(bank.child, bank.browser.clock)

    async def go():
        started = await service.start("Example Bank", "IT", "g")
        assert started["url"]
        [state] = service._pending
        url = f"{PASTE}?state={state}&code=abc"
        return await asyncio.gather(*(service.complete(url, lambda: "g") for _ in range(3)),
                                    return_exceptions=True)
    answers = asyncio.run(go())
    assert sorted(type(a) is dict for a in answers) == [False, False, True]
    assert {a.code for a in answers if isinstance(a, ApiError)} == {"expired_state"}
    assert bank.bank.paths().count("/sessions") == 1


def test_an_approval_for_another_bank_is_refused(bank):
    untouched = bank.file().read_bytes()
    bank.browser.post("/banks/start", {"bank": "Other Bank", "country": "IT"})
    state = bank.bank.calls[-1][1]["json"]["state"]
    answer = complete(bank, f"{PASTE}?state={state}&code=abc")            # the fake says Example Bank
    assert answer.status_code == 409 and answer.json()["error"] == "wrong_bank"
    assert bank.file().read_bytes() == untouched
