"""The states of remote/tailscale.sh. `remote` is the script with a simulated Tailscale."""

from __future__ import annotations

import json
import os
import re

import pytest

from remote.tests.conftest import ADDRESS, LOGIN, SCRIPT, eventually

KEY = "tskey-auth-" + "kInvented1CNTRL-inventedinvented"


def test_off_runs_nothing(remote):
    remote.start()
    assert remote.reaches("off", change="none", known=False, error="")
    before = (remote.config / "status.json").stat().st_mtime_ns
    assert eventually(lambda: (remote.config / "status.json").stat().st_mtime_ns > before)  # alive
    change = remote.wants(False)
    remote.reaches("off", change=change)
    assert remote.calls() == [] and not remote.daemon_alive


def test_login_then_address(remote):
    remote.start()
    change = remote.wants(True, "my-money")
    remote.reaches("starting", change=change)
    remote.answers("NeedsLogin", LOGIN)
    remote.reaches("login", login_url=LOGIN, address="", known=False)
    assert remote.serving() == {}
    remote.set("up.exit", "0")
    remote.answers("Running", domains=[ADDRESS, "other.example-net" + ".ts.net"])
    remote.reaches("active", address=ADDRESS, login_url="", error="", known=True)
    assert remote.serving() == {"TCP": {"443": {"HTTPS": True}}, "Web": {
        f"{ADDRESS}:443": {"Handlers": {"/": {"Proxy": "http://web:3000"}}}}}
    daemon = [c for c in remote.calls() if c.startswith("tailscaled")]
    assert len(daemon) == 1
    assert "--tun=userspace-networking" in daemon[0] and "--no-logs-no-support" in daemon[0]
    assert [c for c in remote.calls() if c.startswith("up")] == [
        "up --reset --hostname=my-money --accept-dns=false"]


def test_funnel_is_never_used(remote):
    code = "\n".join(line for line in SCRIPT.read_text(encoding="utf-8").splitlines()
                     if not line.lstrip().startswith("#"))
    assert "funnel" not in code and "eval" not in code
    remote.start()
    remote.turn_on()
    # someone switched it on by hand: the configuration goes back to ours
    remote.set("serve.json", json.dumps({**remote.serving(), "AllowFunnel": {f"{ADDRESS}:443": True}}, indent=2))
    assert eventually(lambda: "AllowFunnel" not in remote.serving())
    remote.reaches("active")


def test_turning_off_leaves_no_process_and_nothing_served(remote):
    remote.start()
    remote.turn_on()
    change = remote.wants(False)
    remote.reaches("off", change=change, address="", login_url="", known=True)
    assert not remote.daemon_alive and remote.serving() == {}
    calls = remote.calls()
    assert calls[-2:] == ["serve set-raw", "down"]


def test_turning_off_works_even_when_tailscale_refuses(remote):
    remote.start()
    remote.turn_on()
    remote.set("serve-refused")
    remote.reaches("off", change=remote.wants(False))
    assert not remote.daemon_alive


def test_turning_off_while_waiting_for_the_login(remote):
    remote.answers("NeedsLogin", LOGIN)
    remote.start()
    remote.wants(True)
    remote.reaches("login")
    remote.reaches("off", change=remote.wants(False), login_url="", known=False)
    assert not remote.daemon_alive


def test_on_again_needs_no_login(remote):
    remote.start()
    remote.turn_on()
    remote.reaches("off", change=remote.wants(False))
    remote.reaches("active", change=remote.wants(True))
    assert remote.serving()["Web"]


def test_a_new_name_is_applied(remote):
    remote.start()
    remote.turn_on()
    other = "casa.example-net" + ".ts.net"
    remote.answers("Running", domains=[other])
    remote.reaches("active", change=remote.wants(True, "casa"), address=other)
    assert list(remote.serving()["Web"]) == [f"{other}:443"]


# ------------------------------------------------------------------------------- the auth key

def _key(remote, text=KEY):
    path = remote.config / "authkey"
    path.write_text(text + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def test_the_key_is_used_once_and_erased(remote):
    path = _key(remote)
    remote.start()
    # An install that starts with the key already there and remote access off: nobody wants it.
    remote.reaches("off")
    assert not path.exists()
    path = _key(remote)
    remote.wants(True)
    assert eventually(lambda: (remote.world / "key-used").exists())
    assert (remote.world / "key-used").read_text(encoding="utf-8").strip() == KEY
    assert not path.exists()
    remote.set("up.exit", "0")
    remote.answers("Running", domains=[ADDRESS])
    remote.reaches("active")
    assert eventually(lambda: not (remote.run / "key").exists())
    remote.stop()
    assert KEY not in "\n".join(remote.calls()) + remote.output       # nor in the list of processes


def test_the_key_waits_for_a_daemon_that_starts_slowly(remote):
    _key(remote)
    remote.set("slow", "1")
    remote.start()
    remote.wants(True)
    assert eventually(lambda: (remote.world / "key-used").exists())
    assert len([c for c in remote.calls() if c.startswith("up")]) == 1


def test_a_refused_key_falls_back_to_the_link(remote):
    _key(remote)
    remote.start()
    remote.set("up.exit", "1")
    remote.wants(True)
    assert eventually(lambda: (remote.world / "key-used").exists())
    (remote.world / "up.exit").unlink(missing_ok=True)
    remote.answers("NeedsLogin", LOGIN)
    remote.reaches("login", login_url=LOGIN, error="auth_key")
    assert not (remote.run / "key").exists() and not (remote.config / "authkey").exists()


def test_no_internet_is_not_a_refused_key(remote):
    """Seen with 1.106.6: offline Tailscale says NeedsLogin with no address, and `up` goes on
    trying. With `--timeout` it ended with an error, as for a refused key."""
    _key(remote)
    remote.start(REMOTE_PATIENCE="3")
    remote.wants(True)                                      # NeedsLogin, no address, `up` waits
    remote.reaches("starting", error="no_answer")
    [up] = [c for c in remote.calls() if c.startswith("up")]
    assert "--timeout" not in up
    remote.set("up.exit", "0")                              # back online: the same key works
    remote.answers("Running", domains=[ADDRESS])
    remote.reaches("active", error="")
    assert len([c for c in remote.calls() if c.startswith("up")]) == 1


def test_a_key_that_failed_is_called_refused_only_when_tailscale_answers(remote):
    _key(remote)
    remote.start(REMOTE_PATIENCE="3")
    remote.set("up.exit", "1")
    remote.wants(True)
    remote.reaches("starting", error="no_answer")
    remote.answers("NeedsLogin", LOGIN)                     # the address comes from Tailscale
    remote.reaches("login", error="auth_key")
    remote.answers("NeedsLogin")
    remote.reaches("starting", error="no_answer")


@pytest.mark.parametrize("text", ["tskey-api-invented", "tskey-auth-", "tskey-auth-a b", "tskey-auth-a;reboot",
                                  "$(reboot)", "", "file:/etc/passwd"])
def test_a_key_of_another_shape_is_never_used(remote, text):
    remote.start()
    remote.reaches("off")
    path = _key(remote, text)
    remote.wants(True)
    remote.answers("NeedsLogin", LOGIN)
    remote.reaches("login", error="auth_key")
    assert not path.exists() and not (remote.world / "key-used").exists()


def test_a_key_that_is_a_link_is_not_followed(remote, tmp_path):
    secret = tmp_path / "other"
    secret.write_text(KEY, encoding="utf-8")
    remote.start()
    remote.reaches("off")
    (remote.config / "authkey").symlink_to(secret)
    remote.wants(True)
    remote.answers("NeedsLogin", LOGIN)
    remote.reaches("login")
    assert not (remote.world / "key-used").exists() and secret.exists()


# --------------------------------------------------------------------------- what can go wrong

def test_https_not_switched_on(remote):
    remote.answers("Running", domains=None)
    remote.set("up.exit", "0")
    remote.start()
    remote.wants(True)
    remote.reaches("https", address="", known=True)
    assert "serve set-raw" not in remote.calls()
    remote.answers("Running", domains=[ADDRESS])     # the user switches it on: nothing else to do
    remote.reaches("active", address=ADDRESS)
    remote.answers("Running", domains=None)          # and off again
    remote.reaches("https", address="")
    assert remote.serving() == {}


def test_waiting_for_the_administrator(remote):
    remote.answers("NeedsMachineAuth")
    remote.start()
    remote.wants(True)
    remote.reaches("approval")


def test_the_login_expires(remote):
    remote.start()
    remote.turn_on()
    (remote.world / "up.exit").unlink()
    remote.answers("NeedsLogin")
    remote.reaches("starting", address="")
    assert eventually(lambda: len([c for c in remote.calls() if c.startswith("up")]) == 2)
    remote.answers("NeedsLogin", LOGIN)
    remote.reaches("login", login_url=LOGIN)


def test_no_answer_from_tailscale(remote):
    remote.answers("NoState")
    remote.start(REMOTE_PATIENCE="3")
    remote.wants(True)
    remote.reaches("starting", error="no_answer")
    remote.answers("NeedsLogin", LOGIN)
    remote.reaches("login", error="")


def test_serve_refused(remote):
    remote.set("serve-refused")
    remote.answers("Running", domains=[ADDRESS])
    remote.start()
    remote.wants(True)
    remote.reaches("starting", error="serve", address="")
    (remote.world / "serve-refused").unlink()
    remote.reaches("active", error="")


def test_a_daemon_that_stops_is_started_again(remote):
    remote.start()
    remote.turn_on()
    remote.set("crash")
    assert eventually(lambda: len([c for c in remote.calls() if c.startswith("tailscaled")]) == 2)
    remote.reaches("active")


def _looked_again(remote) -> None:
    """The script has read the present answer of Tailscale, and written what it makes of it."""
    def looks():
        return remote.calls().count("status --json --peers=false")
    start = looks()
    assert eventually(lambda: looks() >= start + 3)


def test_another_login_address_is_never_passed_on(remote):
    remote.start(REMOTE_PATIENCE="1")
    remote.wants(True)
    remote.reaches("starting", error="no_answer")
    for url in ("http://login.tailscale.com/a/x", "https://login.tailscale.com.evil.example/a/x",
                "https://login.tailscale.com" + "@evil.example/", "https://evil.example/a/x",
                "https://login.tailscale.com/", "https://login.tailscale.com/a/x?next=evil",
                "https://login.tailscale.com/a/x\\u0022", "javascript:alert(1)",
                "https://login.tailscale.com/" + "a" * 200):
        remote.answers("NeedsLogin", url)
        _looked_again(remote)
        found = remote.status()
        assert (found["state"], found["login_url"]) == ("starting", ""), url


def test_another_address_is_never_served(remote):
    remote.answers("Running")
    remote.start()
    remote.wants(True)
    remote.reaches("https")
    for domain in ("example.com", "ts.net", "a" + ".ts.net", "x.y.z" + ".ts.net", ".b" + ".ts.net",
                   'a","x.b' + ".ts.net", "A.b" + ".ts.net", "a.b" + ".ts" + ".net.evil.example"):
        remote.answers("Running", domains=[domain])
        _looked_again(remote)
        assert (remote.status()["state"], remote.status()["address"]) == ("https", ""), domain
    assert "serve set-raw" not in remote.calls()


# ------------------------------------------------------------------------- a damaged request

GOOD = {"version": 1, "change": "00000000000000ff", "on": True, "name": "aerarium", "forget": False}


DAMAGED = (
    "", "{}", "not json", json.dumps(GOOD),                                    # not our layout
    json.dumps({**GOOD, "name": "-x"}, indent=2), json.dumps({**GOOD, "name": "x-"}, indent=2),
    json.dumps({**GOOD, "name": "$(touch hacked)"}, indent=2), json.dumps({**GOOD, "name": "a" * 64}, indent=2),
    json.dumps({**GOOD, "name": "Casa"}, indent=2), json.dumps({**GOOD, "name": ""}, indent=2),
    json.dumps({**GOOD, "on": "true"}, indent=2), json.dumps({**GOOD, "on": 1}, indent=2),
    json.dumps({**GOOD, "change": "../../etc"}, indent=2), json.dumps({**GOOD, "version": 2}, indent=2),
    json.dumps({**GOOD, "forget": True}, indent=2), json.dumps({**GOOD, "funnel": True}, indent=2),
    json.dumps(GOOD, indent=2).replace("\n", "\r\n"),
)


def test_a_request_not_as_control_writes_it_starts_nothing(remote):
    remote.start()
    for text in DAMAGED:
        (remote.config / "wanted.json").unlink(missing_ok=True)
        remote.reaches("off", change="none")
        remote.write(text)
        remote.reaches("off", change="damaged", error="wanted")
    assert remote.calls() == []


def test_a_request_that_gets_damaged_means_off(remote):
    remote.start()
    remote.turn_on()
    remote.write(DAMAGED[0])
    remote.reaches("off", change="damaged", error="wanted")
    assert not remote.daemon_alive and remote.serving() == {}


def test_a_missing_request_means_off(remote):
    remote.start()
    remote.turn_on()
    (remote.config / "wanted.json").unlink()
    remote.reaches("off", change="none")
    assert not remote.daemon_alive


# --------------------------------------------------------------------------- leaving and stopping

def test_logging_out_deletes_what_this_machine_knew(remote):
    remote.start()
    remote.turn_on()
    (remote.state / "tailscaled.state").write_text("invented", encoding="utf-8")
    remote.reaches("off", change=remote.wants(False, forget=True), known=False, error="")
    assert "logout" in remote.calls() and not remote.daemon_alive
    assert list(remote.state.iterdir()) == []
    # the container starts again with the same request: there is nothing left to do
    remote.stop()
    before = len(remote.calls())
    remote.start()
    remote.reaches("off", known=False)
    assert len(remote.calls()) == before


def test_logging_out_when_already_off_and_tailscale_does_not_answer(remote):
    remote.start()
    remote.turn_on()
    remote.reaches("off", change=remote.wants(False))
    remote.set("logout-refused")
    remote.reaches("off", change=remote.wants(False, forget=True), known=False, error="not_removed")
    assert list(remote.state.iterdir()) == [] and not remote.daemon_alive


def test_stopping_the_container_stops_everything(remote):
    remote.start()
    remote.turn_on()
    assert remote.stop() == 0
    assert not remote.daemon_alive and not (remote.config / "status.json").exists()


def test_the_log_says_the_state_and_never_the_login_address(remote):
    remote.answers("NeedsLogin", LOGIN)
    remote.start()
    remote.wants(True)
    remote.reaches("login")
    remote.turn_on()
    remote.stop()
    assert re.findall(r"^remote access: (\w+)", remote.output, re.M)[-1] == "active"
    assert "invented0001" not in remote.output and ADDRESS not in remote.output


def test_the_files_are_private(remote):
    remote.start()
    remote.reaches("off")
    if os.name != "nt":
        assert (remote.config / "status.json").stat().st_mode & 0o777 == 0o600
