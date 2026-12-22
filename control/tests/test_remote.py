"""Remote access: the files exchanged with remote/tailscale.sh, and what the page is told."""

from __future__ import annotations

import json
import os
import time

import pytest

from control import remote

TAILNET = ".example-net" + ".ts.net"       # in two pieces: the leak check looks for real ones
ADDRESS = "aerarium" + TAILNET
LOGIN = "https://login.tailscale.com/a/invented0001"
KEY = "tskey-auth-" + "kInvented1CNTRL-inventedinvented"


class Service:
    """The tailscale container, as control sees it: a folder."""

    def __init__(self, browser, folder):
        self.browser, self.folder = browser, folder / "remote"

    def wanted(self) -> dict:
        return json.loads((self.folder / "wanted.json").read_text(encoding="utf-8"))

    def says(self, state="off", age=0, **fields) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        change = self.wanted()["change"] if (self.folder / "wanted.json").exists() else "none"
        data = {"version": 1, "change": change, "state": state, "login_url": "", "address": "",
                "error": "", "known": False, **fields}
        path = self.folder / "status.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        then = time.time() - age
        os.utime(path, (then, then))

    def put(self, body, **kwargs):
        return self.browser.send("PUT", "/remote", json=body, **kwargs)

    def view(self, **kwargs) -> dict:
        answer = self.browser.get("/remote", **kwargs)
        assert answer.status_code == 200, answer.text
        return answer.json()


@pytest.fixture
def service(signed_in, settings_folder):
    return Service(signed_in, settings_folder)


def test_needs_a_session_and_our_own_page(browser, settings_folder):
    assert browser.get("/remote").status_code == 401
    assert browser.send("PUT", "/remote", json={"on": True}).status_code == 401
    assert browser.post("/remote/logout").status_code == 401
    browser.setup()
    for method, path in (("PUT", "/remote"), ("POST", "/remote/logout")):
        answer = browser.send(method, path, json={"on": True}, origin="https://evil.example")
        assert (answer.status_code, answer.json()["error"]) == (403, "forbidden_origin")
    assert not (settings_folder / "remote").exists()


def test_an_install_without_the_service(service):
    assert service.view() == {"state": "not_running", "on": False, "name": "aerarium", "error": None,
                              "address": None, "login_url": None, "known": False,
                              "managed_outside": False, "base_url": "",
                              "dashboard_protected": False}
    for answer in (service.put({"on": True, "auth_key": KEY}), service.browser.post("/remote/logout")):
        assert (answer.status_code, answer.json()["error"]) == (409, "remote_not_running")
        assert "docker compose up -d tailscale" in answer.json()["message"]
    assert not service.folder.exists()             # nothing left behind to happen later
    assert service.put({"on": False}).status_code == 200     # off is always accepted


def test_a_service_that_gave_no_sign_of_life_is_not_running(service):
    service.says("active", address=ADDRESS, age=remote.STALE_SECONDS + 5)
    assert service.view()["state"] == "not_running" and service.view()["address"] is None


def test_from_on_to_the_address_and_off(service):
    service.says("off")
    assert service.view()["state"] == "off"
    answer = service.put({"on": True, "name": "my-money"})
    assert (answer.status_code, answer.json()["state"], answer.json()["on"]) == (200, "starting", True)
    assert service.view()["name"] == "my-money"
    service.says("login", login_url=LOGIN)
    assert (service.view()["state"], service.view()["login_url"]) == ("login", LOGIN)
    service.says("active", address=ADDRESS, known=True)
    view = service.view()
    assert (view["state"], view["address"], view["login_url"], view["known"]) == ("active", ADDRESS, None, True)
    assert service.put({"on": False}).json()["state"] == "stopping"
    assert service.view()["address"] is None
    service.says("off", known=True)
    assert service.view()["state"] == "off"
    assert service.wanted()["name"] == "my-money"          # proposed again next time


def test_what_is_written_is_what_the_script_reads(service):
    """Letter by letter: remote/tailscale.sh reads lines, not JSON."""
    service.says("off")
    service.put({"on": True, "name": "casa-2"})
    path = service.folder / "wanted.json"
    change = service.wanted()["change"]
    assert path.read_text(encoding="utf-8") == (
        f'{{\n  "change": "{change}",\n  "forget": false,\n  "name": "casa-2",\n  "on": true,\n  "version": 1\n}}\n')
    assert len(change) == 16 and set(change) <= set("0123456789abcdef")
    service.says("active", address=ADDRESS)
    assert service.browser.post("/remote/logout").status_code == 200
    data = service.wanted()
    assert (data["on"], data["forget"]) == (False, True) and data["change"] != change
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("name", ["", "-a", "a-", "Casa", "a b", "a.b", "a_b", "à", "a" * 64, "a\n", "$(x)", "--ssh"])
def test_a_wrong_name(service, name):
    service.says("off")
    answer = service.put({"on": True, "name": name})
    assert (answer.status_code, answer.json()["error"]) == (422, "bad_machine_name")
    assert not (service.folder / "wanted.json").exists()


@pytest.mark.parametrize("body", [{}, [], {"on": "true"}, {"on": 1}, {"on": True, "name": 5}, {"on": True, "auth_key": None},
                                  {"on": True, "funnel": True}, {"on": False, "auth_key": KEY}, None])
def test_another_shape(service, body):
    service.says("off")
    assert service.put(body).status_code == 400
    assert not (service.folder / "wanted.json").exists()


# ------------------------------------------------------------------------------- the auth key

def test_the_key_is_handed_over_and_never_comes_back(service, capsys):
    service.says("off")
    answers = [service.put({"on": True, "auth_key": KEY})]
    path = service.folder / "authkey"
    assert answers[0].status_code == 200 and path.read_text(encoding="utf-8") == KEY + "\n"
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600
    service.says("active", address=ADDRESS)
    answers += [service.browser.get("/remote"), service.browser.get("/settings"),
                service.put({"on": True, "auth_key": KEY + " "}), service.put({"on": True, "auth_key": KEY + "\nx"})]
    assert [a.status_code for a in answers[-2:]] == [422, 422]
    # turned off before the service took it: it does not stay on the disk
    answers.append(service.put({"on": False}))
    assert not path.exists()
    logs = "\n".join(r.getMessage() for r in service.browser.caplog.records)
    out = capsys.readouterr()
    everything = "\n".join([a.text + str(a.headers) for a in answers] + [logs, out.out, out.err])
    assert "invented" not in everything.replace(LOGIN, "") and KEY not in everything
    assert KEY not in (service.folder / "wanted.json").read_text(encoding="utf-8")


@pytest.mark.parametrize("key", ["", "tskey-auth-", "tskey-api-x", "tskey-client-x", "x", "tskey-auth-a;b",
                                 "file:/etc/passwd", "tskey-auth-" + "a" * 201])
def test_something_else_is_not_a_key(service, key):
    service.says("off")
    answer = service.put({"on": True, "auth_key": key})
    assert (answer.status_code, answer.json()["error"]) == (422, "bad_auth_key")
    assert not (service.folder / "authkey").exists()


def _age(path, seconds):
    then = time.time() - seconds
    os.utime(path, (then, then))


def test_a_key_nobody_takes_is_deleted(service):
    """The container crashed a moment ago: its last sign of life still looks recent."""
    path = service.folder / "authkey"
    service.says("off")
    service.put({"on": True, "auth_key": KEY})
    remote.expire_key()
    assert path.exists()                                    # the service still has time to take it
    _age(path, remote.KEY_SECONDS + 1)
    remote.expire_key()
    assert not path.exists()
    service.put({"on": True, "auth_key": KEY})
    _age(path, -3600)                                       # written before the clock was set right
    remote.expire_key()
    assert not path.exists()
    remote.expire_key()                                     # nothing there: nothing to do


def test_a_key_goes_as_soon_as_the_service_is_not_running(service):
    service.says("off")
    service.put({"on": True, "auth_key": KEY})
    (service.folder / "status.json").unlink()
    remote.expire_key()
    assert not (service.folder / "authkey").exists()


def test_control_deletes_the_key_at_its_start_and_while_it_runs(service, monkeypatch):
    monkeypatch.setattr(remote, "WATCH_SECONDS", 0.02)
    service.says("off")
    path = service.folder / "authkey"
    path.write_text(KEY, encoding="utf-8")                  # left by a control that was stopped
    with service.browser.client:
        assert not path.exists()
        path.write_text(KEY, encoding="utf-8")
        _age(path, remote.KEY_SECONDS + 1)
        end = time.monotonic() + 5
        while path.exists() and time.monotonic() < end:
            time.sleep(0.02)
        assert not path.exists()


def test_a_folder_that_cannot_be_written(service, monkeypatch):
    service.says("off")

    def full(*_):
        raise OSError("no space, " + KEY)
    monkeypatch.setattr(remote.overrides, "write_atomic", full)
    answer = service.put({"on": True, "auth_key": KEY})
    assert (answer.status_code, answer.json()["error"]) == (500, "remote_not_saved")
    assert not (service.folder / "authkey").exists()
    assert KEY not in answer.text + "\n".join(r.getMessage() for r in service.browser.caplog.records)


# ------------------------------------------------------------------- the answer is not trusted

@pytest.mark.parametrize("url", ["https://evil.example/a/x", "http://login.tailscale.com/a/x", "javascript:alert(1)",
                                 "https://login.tailscale.com.evil.example/a", "https://login.tailscale.com",
                                 "https://login.tailscale.com/a?x=1", LOGIN + "\n", 5, None])
def test_a_login_address_elsewhere_is_not_shown(service, url):
    service.says("off")
    service.put({"on": True})
    service.says("login", login_url=url)
    assert (service.view()["state"], service.view()["login_url"]) == ("starting", None)


@pytest.mark.parametrize("address", ["evil.example", "a.b.c" + ".ts.net", "ts.net", "<b>" + TAILNET, ADDRESS + "/x", ADDRESS + "\n", 5, None])
def test_an_address_elsewhere_is_not_shown(service, address):
    service.says("off")
    service.put({"on": True})
    service.says("active", address=address)
    assert (service.view()["state"], service.view()["address"]) == ("starting", None)


def test_unknown_words_do_not_pass(service):
    service.says("hacked", error="<script>", known="yes")
    view = service.view()
    assert (view["state"], view["error"], view["known"]) == ("starting", None, False)


@pytest.mark.parametrize("text", ["", "[]", "nope", '{"state": "off"' + " " * 5000 + "}", "[" * 3000])
def test_a_damaged_status_means_not_running(service, text):
    service.says("off")
    (service.folder / "status.json").write_text(text, encoding="utf-8")
    assert service.view()["state"] == "not_running"


@pytest.mark.skipif(os.name == "nt", reason="links and pipes of a Linux container")
def test_a_link_or_a_pipe_in_place_of_the_status(service, settings_folder):
    service.says("off")
    path = service.folder / "status.json"
    path.unlink()
    other = settings_folder / "other.json"
    other.write_text(json.dumps({"state": "off", "change": "none"}), encoding="utf-8")
    path.symlink_to(other)
    assert service.view()["state"] == "not_running"
    path.unlink()
    os.mkfifo(path)
    assert service.view()["state"] == "not_running"


def test_a_damaged_request_counts_as_off(service):
    service.says("off")
    (service.folder / "wanted.json").write_text('{"on": true, "name": "--ssh", "change": "x"}', encoding="utf-8")
    assert (service.view()["on"], service.view()["name"]) == (False, "aerarium")
    service.says("off", change="damaged", error="wanted")
    assert (service.view()["state"], service.view()["error"]) == ("off", "wanted")


# ------------------------------------------------------------------------ where the page is open

def test_tailscale_managed_outside_the_application(service):
    other = {"host": "home" + TAILNET, "proto": "https"}
    assert service.view(**other)["managed_outside"] is True               # no service at all
    service.says("off")
    assert service.view(**other)["managed_outside"] is True
    assert service.view()["managed_outside"] is False                     # from this computer
    service.put({"on": True})
    service.says("active", address=ADDRESS)
    assert service.view(**other)["managed_outside"] is False
    assert service.view(host=ADDRESS, proto="https")["managed_outside"] is False
    # turned off from the very address that is about to stop: not "outside"
    assert service.put({"on": False}, host=ADDRESS, proto="https").json()["managed_outside"] is False


def test_the_address_in_use_is_reported(service, monkeypatch):
    monkeypatch.setenv("APP_BASE_URL", "https://" + ADDRESS)
    assert service.view()["base_url"] == "https://" + ADDRESS
    assert service.browser.put({"set": {"APP_BASE_URL": "https://other" + TAILNET}}).status_code == 200
    assert service.view()["base_url"] == "https://other" + TAILNET


def test_the_page_knows_whether_the_dashboard_asks_for_the_password(service, monkeypatch):
    assert service.view()["dashboard_protected"] is False
    assert service.browser.put({"set": {"DASHBOARD_LOGIN_REQUIRED": "true"}}).status_code == 200
    assert service.view()["dashboard_protected"] is True
    assert service.browser.put({"remove": ["DASHBOARD_LOGIN_REQUIRED"]}).status_code == 200
    monkeypatch.setenv("DASHBOARD_LOGIN_REQUIRED", "maybe")     # unreadable: `web` asks for it
    assert service.view()["dashboard_protected"] is True


def test_a_session_that_ends_meanwhile_changes_nothing(service):
    service.says("off")

    def ended():
        raise RuntimeError
    for call in (lambda: remote.change(True, "casa", KEY, "localhost", ended), lambda: remote.logout("localhost", ended)):
        with pytest.raises(RuntimeError):
            call()
    assert not (service.folder / "wanted.json").exists() and not (service.folder / "authkey").exists()
