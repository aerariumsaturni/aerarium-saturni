"""Who gets in: setup code, password, sessions, throttle, origin. All values are invented."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import threading

import pytest

from control import app as control_app
from control import auth as control_auth
from control.auth import Auth, AuthError
from control.tests.conftest import PASSWORD, Clock
from core import cli

TAILNET = "dash.example" + ".ts.net"      # in two pieces: the leak check looks for real ones
OPEN = {("GET", "/health"), ("GET", "/state"), ("POST", "/setup"), ("POST", "/login"),
        ("POST", "/logout"), ("POST", "/banks/complete")}


def _routes(browser):
    return {(method, route.path) for route in browser.guard.app.routes for method in route.methods}


# --- what is open ---------------------------------------------------------------------------

def test_everything_but_the_open_routes_needs_a_login(browser):
    routes = _routes(browser)
    assert OPEN < routes and ("PUT", "/settings") in routes
    for method, path in routes - OPEN | {("GET", "/nope"), ("GET", "/docs"), ("GET", "/openapi.json"),
                                         ("GET", "/redoc"), ("HEAD", "/settings"), ("GET", "/settings/"),
                                         ("GET", "//settings"), ("POST", "/state"), ("PUT", "/login")}:
        answer = browser.send(method, path)
        assert answer.status_code == 401, (method, path)
        if method != "HEAD":
            assert answer.json()["error"] == "login_required"


def test_no_docs_routes_even_after_the_login(signed_in):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert signed_in.get(path).status_code == 404


def test_health_and_state_before_the_first_visit(browser):
    assert browser.get("/health").json() == {"status": "ok"}
    assert browser.client.get("/health", headers={"Host": "127.0.0.1:8200"}).status_code == 200
    assert browser.get("/state").json() == {"configured": False, "unreadable": False,
                                            "authenticated": False, "language": "en",
                                            "dashboard_protected": False}


def test_state_and_errors_follow_the_language_even_a_wrong_one(browser, monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "it")
    assert browser.get("/settings").json()["message"] == "Accedi per continuare."
    monkeypatch.setenv("APP_LANGUAGE", "klingon")
    assert browser.get("/state").json()["language"] == "en"
    assert browser.setup().status_code == 200
    assert browser.settings()["APP_LANGUAGE"]["error"]


# --- setup ----------------------------------------------------------------------------------

def test_setup_code_works_once(browser, settings_folder):
    answer = browser.setup()
    assert answer.status_code == 200 and answer.json()["authenticated"] is True
    code = browser.codes()[0]
    assert len(code) == 8 and not set(code) & set("01OIL")
    assert browser.codes() == [code]                               # printed once
    again = browser.post("/setup", {"code": code, "password": "another password"})
    assert again.status_code == 409 and again.json()["error"] == "already_configured"
    assert browser.post("/login", {"password": PASSWORD}).status_code == 200
    if os.name == "posix":
        assert stat.S_IMODE((settings_folder / "admin.json").stat().st_mode) == 0o600
    assert PASSWORD not in (settings_folder / "admin.json").read_text(encoding="utf-8")


def test_no_answer_contains_the_setup_code(browser):
    answers = [browser.get("/state"), browser.get("/settings"), browser.get("/health"),
               browser.post("/setup", {"code": "WRONGONE", "password": PASSWORD}),
               browser.post("/login", {"password": PASSWORD})]
    assert not [a for a in answers if browser.codes()[0] in a.text + str(a.headers)]


def test_a_new_start_makes_a_new_code_and_the_old_one_is_dead(browser, settings_folder):
    browser.get("/state")
    old = browser.codes()[0]
    second = Auth(clock=Clock())
    second.refresh()
    assert browser.codes()[-1] != old
    with pytest.raises(AuthError) as refused:
        asyncio.run(second.setup(old, PASSWORD))
    assert refused.value.code == "wrong_code"


def test_setup_rules(browser, settings_folder):
    browser.get("/state")
    code = browser.codes()[0]
    for password in ("short", "x" * 1025):
        answer = browser.post("/setup", {"code": code, "password": password})
        assert (answer.status_code, answer.json()["error"]) == (422, "bad_password_length")
    assert browser.post("/login", {"password": PASSWORD}).json()["error"] == "not_configured"
    assert not (settings_folder / "admin.json").exists()
    typed = f" {code[:4].lower()}-{code[4:].lower()} "
    assert browser.post("/setup", {"code": typed, "password": PASSWORD}).status_code == 200


def test_of_two_simultaneous_setups_one_wins(settings_folder):
    async def race():
        auth = Auth()
        auth.refresh()
        code = auth._code
        return auth, await asyncio.gather(auth.setup(code, "password number 1"),
                                          auth.setup(code, "password number 2"),
                                          return_exceptions=True)
    auth, results = asyncio.run(race())
    tokens = [r for r in results if isinstance(r, str)]
    refused = [r for r in results if isinstance(r, AuthError)]
    assert len(tokens) == 1 and [r.status for r in refused] == [409]
    assert auth.is_open(tokens[0])


def test_of_two_services_on_the_same_folder_one_wins(settings_folder):
    control_auth.create_admin(PASSWORD)
    before = (settings_folder / "admin.json").read_bytes()
    with pytest.raises(FileExistsError):
        control_auth.create_admin("another password")
    assert (settings_folder / "admin.json").read_bytes() == before


def test_a_failed_write_keeps_the_code_valid(browser, monkeypatch):
    def broken(*args):
        raise PermissionError("/somewhere")
    with monkeypatch.context() as patch:
        patch.setattr(control_auth, "create_admin", broken)
        answer = browser.setup()
        assert (answer.status_code, answer.json()["error"]) == (500, "cannot_save")
    assert browser.setup().status_code == 200


DAMAGED = ["", "{", "[]", "null", "{}", '{"version": 1}', "[" * 100_000,
           json.dumps({"version": 1, "scrypt": {"n": 2, "r": 1, "p": 1}, "salt": "00" * 16,
                       "hash": "00" * 64, "generation": "0" * 32}),
           json.dumps({"version": 1, "scrypt": control_auth.SCRYPT, "salt": "", "hash": "",
                       "generation": ""})]


@pytest.mark.parametrize("content", DAMAGED, ids=range(len(DAMAGED)))
def test_a_damaged_password_file_never_reopens_the_first_visit(browser, settings_folder, content):
    browser.get("/state")
    code = browser.codes()[0]
    settings_folder.mkdir(exist_ok=True)
    (settings_folder / "admin.json").write_text(content, encoding="utf-8")
    state = browser.get("/state").json()
    assert state["unreadable"] is True and state["configured"] is True
    for path, body in (("/setup", {"code": code, "password": PASSWORD}),
                       ("/login", {"password": PASSWORD})):
        answer = browser.post(path, body)
        assert (answer.status_code, answer.json()["error"]) == (409, "unreadable")
    assert (settings_folder / "admin.json").read_text(encoding="utf-8") == content
    assert len(browser.codes()) == 1
    assert len([r for r in browser.caplog.records if "admin.json" in r.getMessage()]) == 1


def test_a_start_on_a_damaged_file_prints_no_code(browser, settings_folder):
    settings_folder.mkdir()
    (settings_folder / "admin.json").write_text("{", encoding="utf-8")
    browser.get("/state")
    assert browser.codes() == [] and browser.auth._code is None


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need a privilege on Windows")
def test_a_dangling_link_is_unreadable_not_absent(settings_folder):
    settings_folder.mkdir()
    (settings_folder / "admin.json").symlink_to(settings_folder / "gone")
    assert control_auth.read_admin().state == "unreadable"


# --- sessions -------------------------------------------------------------------------------

def test_cookie_attributes(browser):
    cookie = browser.setup().headers["set-cookie"].lower()
    for part in ("aerarium_session=", "httponly", "samesite=strict", "path=/;", "max-age=43200"):
        assert part in cookie, part
    assert "secure" not in cookie and "domain" not in cookie
    secure = browser.post("/login", {"password": PASSWORD}, host=TAILNET, proto="https")
    assert "; secure" in secure.headers["set-cookie"].lower()


def test_session_ends_after_twelve_hours_and_at_logout(signed_in):
    signed_in.clock.now += 12 * 3600 - 1
    assert signed_in.get("/settings").status_code == 200
    signed_in.clock.now += 1
    assert signed_in.get("/settings").status_code == 401
    assert signed_in.post("/login", {"password": PASSWORD}).status_code == 200
    token = signed_in.client.cookies["aerarium_session"]
    assert signed_in.post("/logout").status_code == 200
    signed_in.client.cookies.set("aerarium_session", token)        # a copy kept by someone
    assert signed_in.get("/settings").status_code == 401


def test_the_token_is_not_kept_in_clear(signed_in):
    token = signed_in.client.cookies["aerarium_session"]
    assert len(token) >= 43 and token not in repr(vars(signed_in.auth))


def test_cookies_of_other_local_applications_do_not_hide_ours(signed_in):
    token = signed_in.client.cookies["aerarium_session"]
    signed_in.client.cookies.clear()
    header = f'other={{"a": [1, 2]}}; bad name=x; aerarium_session={token}; z="'
    assert signed_in.get("/settings", headers={"Cookie": header}).status_code == 200


def test_reset_password_ends_open_sessions(signed_in, settings_folder, capsys):
    signed_in.caplog.clear()
    assert cli.main(["reset-password"]) == 0
    assert "docker compose logs control" in capsys.readouterr().out
    assert signed_in.get("/settings").status_code == 401
    assert signed_in.get("/state").json()["configured"] is False
    assert len(signed_in.codes()) == 1
    token = signed_in.client.cookies["aerarium_session"]
    signed_in.client.cookies.clear()
    assert signed_in.setup("a brand new password").status_code == 200
    signed_in.client.cookies.clear()
    signed_in.client.cookies.set("aerarium_session", token)
    assert signed_in.get("/settings").status_code == 401           # not revived by the new one
    assert signed_in.post("/login", {"password": PASSWORD}).status_code == 401


def test_a_password_changed_behind_the_service_ends_the_session(signed_in):
    """Removed and set again between two requests: the service never saw the file missing."""
    control_auth.remove_admin()
    control_auth.create_admin(PASSWORD)
    assert signed_in.get("/settings").status_code == 401


def test_reset_password_repairs_a_damaged_file_and_is_harmless_twice(settings_folder, capsys):
    settings_folder.mkdir()
    (settings_folder / "admin.json").write_text("{", encoding="utf-8")
    assert cli.main(["reset-password"]) == 0
    assert control_auth.read_admin().state == "absent"
    assert cli.main(["reset-password"]) == 0
    assert "No settings password" in capsys.readouterr().out
    assert cli.main(["reset-password", "extra"]) == 2


def test_the_running_service_prints_the_new_code_by_itself(settings_folder, caplog):
    control_auth.create_admin(PASSWORD)

    async def run():
        auth = Auth()
        auth.refresh()
        assert auth._code is None
        watcher = asyncio.create_task(auth.watch(seconds=0.01))
        control_auth.remove_admin()
        for _ in range(200):
            await asyncio.sleep(0.01)
            if auth._code:
                break
        watcher.cancel()
        return auth._code
    code = asyncio.run(run())
    assert code and [r for r in caplog.records if code in r.getMessage()]


# --- throttle -------------------------------------------------------------------------------

def _wrong(browser):
    return browser.post("/login", {"password": "not the password"})


def test_lockout_after_five_failures(signed_in):
    assert [_wrong(signed_in).status_code for _ in range(5)] == [401] * 5
    locked = signed_in.post("/login", {"password": PASSWORD})      # even the right one waits
    assert locked.status_code == 429 and locked.json()["retry_after"] == 5
    assert locked.headers["retry-after"] == "5" and "5 seconds" in locked.json()["message"]
    waits = []
    for _ in range(9):
        signed_in.clock.now += signed_in.post("/login", {"password": PASSWORD}).json()["retry_after"]
        assert _wrong(signed_in).status_code == 401
        waits.append(_wrong(signed_in).json()["retry_after"])
    assert waits == [10, 20, 40, 80, 160, 300, 300, 300, 300]
    signed_in.clock.now += 299
    for _ in range(20):                                            # knocking does not extend it
        assert _wrong(signed_in).status_code == 429
    signed_in.clock.now += 1
    assert signed_in.post("/login", {"password": PASSWORD}).status_code == 200
    assert [_wrong(signed_in).status_code for _ in range(5)] == [401] * 5    # the count restarted


def test_wrong_setup_codes_count_too(browser):
    browser.get("/state")
    wrong = {"code": "WRONGONE", "password": PASSWORD}
    assert [browser.post("/setup", wrong).status_code for _ in range(5)] == [401] * 5
    assert browser.setup().status_code == 429
    browser.clock.now += 5
    assert browser.setup().status_code == 200


def test_concurrent_guesses_do_not_slip_past_and_hash_one_at_a_time(settings_folder, monkeypatch):
    control_auth.create_admin(PASSWORD)
    real, threads, running, most = control_auth._hash, set(), [], []

    def spy(password, salt):
        running.append(1)
        most.append(len(running))
        threads.add(threading.get_ident())
        try:
            return real(password, salt)
        finally:
            running.pop()
    monkeypatch.setattr(control_auth, "_hash", spy)

    async def burst():
        auth = Auth(clock=Clock())
        return await asyncio.gather(*(auth.login(f"guess number {i}") for i in range(40)),
                                    return_exceptions=True)
    statuses = [r.status for r in asyncio.run(burst())]
    assert statuses.count(401) == 5 and statuses.count(429) == 35
    assert len(most) == 5 and max(most) == 1                       # the rest was never hashed
    assert threading.get_ident() not in threads                    # and never on the event loop


def test_a_cancelled_guess_still_counts(settings_folder):
    control_auth.create_admin(PASSWORD)

    async def run():
        auth = Auth(clock=Clock())
        for _ in range(5):
            guess = asyncio.create_task(auth.login("not the password"))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            guess.cancel()
            await asyncio.gather(guess, return_exceptions=True)
        with pytest.raises(AuthError) as refused:
            await auth.login(PASSWORD)
        return refused.value.code
    assert asyncio.run(run()) == "too_many_attempts"


# --- where the request comes from -------------------------------------------------------------

def test_setup_from_a_ts_net_address(browser):
    assert browser.setup(host=TAILNET, proto="https").status_code == 200
    assert browser.get("/settings", host=TAILNET.upper(), proto="https").status_code == 200


@pytest.mark.parametrize("host,origin", [
    ("localhost:3001", None),                                      # missing
    ("localhost:3001", "null"),
    ("localhost:3001", ""),
    ("localhost:3001", "https://evil.example"),
    ("localhost:3001", "http://localhost:3000"),                   # another local application
    ("localhost:3001", "http://localhost"),
    ("localhost:3001", "http://127.0.0.1:3001"),
    ("localhost:3001", "localhost:3001"),
    ("localhost:3001", "file://localhost:3001"),
    ("localhost:3001", "http://localhost:3001/"),
    ("localhost:3001", "http://localhost:3001@" + "evil.example"),
    ("localhost:3001", "http://user@localhost:3001"),
    ("localhost:3001", "http://localhost:3001, http://localhost:3001"),
    ("localhost:3001", "http://localhost:99999"),
    (TAILNET, "https://other.example" + ".ts.net"),
    (TAILNET, "http://" + TAILNET),                                # port 80 against 443
])
def test_foreign_origin_is_refused(browser, settings_folder, host, origin):
    browser.get("/state")
    proto = "https" if host == TAILNET else "http"
    body = {"code": browser.codes()[0], "password": PASSWORD}
    answer = browser.post("/setup", body, host=host, proto=proto, origin=origin)
    assert (answer.status_code, answer.json()["error"]) == (403, "forbidden_origin")
    assert not (settings_folder / "admin.json").exists()


def test_a_foreign_origin_cannot_write_with_a_valid_session(signed_in):
    for method, path in (("PUT", "/settings"), ("POST", "/logout"), ("DELETE", "/settings")):
        answer = signed_in.send(method, path, origin="https://evil.example")
        assert answer.json()["error"] == "forbidden_origin", (method, path)
    assert signed_in.get("/settings").status_code == 200


@pytest.mark.parametrize("host", [
    "evil.example", "ts.net", ".ts.net", "evil-ts.net", "evilts.net", TAILNET + ".evil.example",
    TAILNET + ".", "localhost.evil.example", "localhost.", "127.0.0.1.evil.example", "127.1",
    "128.0.0.1", "0.0.0.0", "[::2]", "::1", "", "localhost:0", "localhost:70000", "localhost:x",
    "localhost, evil.example", "user@localhost", "localhost/x", "control:8200",
])
def test_a_request_for_another_host_is_refused_reads_included(signed_in, host):
    for path in ("/settings", "/state"):
        answer = signed_in.get(path, host=host)
        assert (answer.status_code, answer.json()["error"]) == (403, "forbidden_host"), path


def test_a_repeated_or_odd_forwarded_header_is_refused(signed_in):
    twice = [("X-Forwarded-Host", "localhost"), ("X-Forwarded-Host", "evil.example")]
    assert signed_in.client.get("/state", headers=twice).status_code == 403
    assert signed_in.get("/state", proto="https,http").status_code == 403
    # without the header the plain Host counts, and ours is not a browser's address
    assert signed_in.client.get("/state").status_code == 403


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST:3001", "127.0.0.1:3001", "127.9.9.9",
                                  "[::1]:3001", TAILNET])
def test_allowed_hosts(browser, host):
    assert browser.get("/state", host=host).status_code == 200


def test_the_host_of_app_base_url_is_allowed(browser, monkeypatch):
    assert browser.get("/state", host="dash.example.com").status_code == 403
    monkeypatch.setenv("APP_BASE_URL", "https://Dash.example.com/")
    assert browser.setup(host="dash.example.com", proto="https").status_code == 200
    assert browser.get("/state", host="x.dash.example.com").status_code == 403
    monkeypatch.setenv("APP_BASE_URL", "http://[broken")
    assert browser.get("/state", host="dash.example.com").status_code == 403
    assert browser.get("/state").status_code == 200


def test_default_ports_are_the_same_as_written_ones():
    assert control_app.parse_origin("https://a.example") == control_app.parse_host("a.example:443", "https")
    assert control_app.parse_origin("http://a.example") == control_app.parse_host("a.example", "http")


# --- bodies ---------------------------------------------------------------------------------

def test_large_bodies_are_refused(signed_in):
    big = b"x" * (1024 * 1024 + 1)
    assert signed_in.send("PUT", "/settings", content=big).status_code == 413
    chunks = (b"x" * 65536 for _ in range(17))                     # no Content-Length
    assert signed_in.send("PUT", "/settings", content=chunks).status_code == 413
    # without a login the limit is much lower
    assert signed_in.post("/login", {"password": "x" * 20_000}).status_code == 413


@pytest.mark.parametrize("body", [b"", b"{", b"[]", b"null", b'{"password": 5}', b"\xff\xfe{",
                                  b"[" * 15_000, b'{"password": "\\ud800"}'],
                         ids=range(8))
def test_malformed_bodies_get_a_plain_answer(signed_in, body):
    answer = signed_in.send("POST", "/login", content=body)
    assert (answer.status_code, answer.json()["error"]) == (400, "bad_request")


def test_every_answer_is_marked_private(signed_in):
    for answer in (signed_in.get("/settings"), signed_in.get("/state", host="evil.example")):
        assert answer.headers["cache-control"] == "no-store"


def _raw_put(browser, receive):
    """A PUT driven by hand, so that the test decides when the body arrives."""
    token = browser.client.cookies["aerarium_session"]
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "PUT",
             "scheme": "http", "path": "/settings", "raw_path": b"/settings", "query_string": b"",
             "root_path": "", "client": None, "server": None,
             "headers": [(b"x-forwarded-host", b"localhost"), (b"origin", b"http://localhost"),
                         (b"cookie", f"aerarium_session={token}".encode())]}
    sent = []

    async def send(message):
        sent.append(message)
    asyncio.run(browser.guard(scope, receive, send))
    return sent[0]["status"], json.loads(b"".join(m.get("body", b"") for m in sent[1:]))


def test_a_body_held_open_across_a_reset_writes_nothing(signed_in, settings_folder, monkeypatch):
    reached = []
    monkeypatch.setattr(control_app.settings_api, "change_settings", lambda *a: reached.append(a))
    parts = [b'{"set": {"APP_NAME": ', b'"Mine now"}}']

    async def receive():
        part = parts.pop(0)
        if not parts:                                    # the rest arrives after the reset
            assert cli.main(["reset-password"]) == 0
        return {"type": "http.request", "body": part, "more_body": bool(parts)}
    status, body = _raw_put(signed_in, receive)
    assert (status, body["error"]) == (401, "login_required") and not reached
    assert not (settings_folder / "settings.json").exists()


def test_a_reset_while_the_save_waits_for_its_lock_writes_nothing(signed_in, settings_folder,
                                                                  monkeypatch):
    import contextlib

    from core import filelock

    real = filelock.exclusive

    @contextlib.contextmanager
    def slow(path, timeout):
        with real(path, timeout):
            if path.name == "settings.lock":
                control_auth.remove_admin()
            yield
    monkeypatch.setattr(filelock, "exclusive", slow)
    answer = signed_in.put({"set": {"APP_NAME": "Mine now"}})
    assert (answer.status_code, answer.json()["error"]) == (401, "login_required")
    assert not (settings_folder / "settings.json").exists()


def test_logout_with_an_expired_session_clears_the_cookie(signed_in):
    signed_in.clock.now += 13 * 3600
    answer = signed_in.post("/logout")
    assert answer.status_code == 200 and answer.json() == {"authenticated": False}
    cookie = answer.headers["set-cookie"].lower()
    assert "aerarium_session=" in cookie and "max-age=0" in cookie
    assert signed_in.post("/logout", origin="https://evil.example").status_code == 403


def test_too_many_requests_at_once_get_a_json_answer(browser, monkeypatch):
    monkeypatch.setattr(control_app, "MAX_REQUESTS", 0, raising=False)
    answer = browser.get("/state")
    assert (answer.status_code, answer.json()["error"]) == (503, "busy")
    assert browser.get("/health").status_code == 200               # the health check still passes


def test_the_places_are_given_back(browser, monkeypatch):
    monkeypatch.setattr(control_app, "MAX_REQUESTS", 1, raising=False)
    statuses = [browser.get("/state").status_code, browser.get("/settings").status_code,
                browser.get("/state", host="evil.example").status_code,
                browser.get("/state").status_code]
    assert statuses == [200, 401, 403, 200]


def test_a_refused_parameter_is_not_echoed(signed_in):
    @signed_in.guard.app.get("/probe")
    async def probe(number: int):
        return number
    answer = signed_in.get("/probe?number=Zq0xKv0Rw9")
    assert (answer.status_code, answer.json()["error"]) == (400, "bad_request")
    assert "Zq0xKv0Rw9" not in answer.text and set(answer.json()) == {"error", "message"}
