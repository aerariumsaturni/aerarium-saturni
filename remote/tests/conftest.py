"""The script of the `tailscale` service with a simulated Tailscale: nothing leaves this computer."""

from __future__ import annotations

import json
import os
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tailscale.sh"
ADDRESS = "aerarium.example-net" + ".ts.net"     # in two pieces: the leak check looks for real ones
LOGIN = "https://login.tailscale.com/a/invented0001"

# `world/` holds what Tailscale would answer; `world/calls` every command it was given.
TAILSCALED = """#!/bin/sh
echo "tailscaled $*" >>"$WORLD/calls"
echo "a line with $(cat "$WORLD/secret")"
trap 'rm -f "$WORLD/alive"; exit 0' TERM
sleep "$(cat "$WORLD/slow" 2>/dev/null || echo 0)"
: >"$WORLD/alive"
while [ ! -e "$WORLD/crash" ]; do sleep 0.05; done
rm -f "$WORLD/alive" "$WORLD/crash"
"""
TAILSCALE = """#!/bin/sh
[ "$1" = "--socket=$REMOTE_RUN/tailscaled.sock" ] || exit 9
shift
echo "$*" >>"$WORLD/calls"
[ -e "$WORLD/alive" ] || exit 1
case "$*" in
    "status --json --peers=false") cat "$WORLD/status.json" ;;
    "serve status --json") cat "$WORLD/serve.json" 2>/dev/null || echo '{}' ;;
    "serve set-raw")
        [ ! -e "$WORLD/serve-refused" ] || { cat >/dev/null; exit 1; }
        python3 -c 'import json, sys; print(json.dumps(json.load(sys.stdin), indent=2))' >"$WORLD/serve.tmp"
        mv "$WORLD/serve.tmp" "$WORLD/serve.json" ;;
    "up "*)
        echo "To authenticate, visit: $(cat "$WORLD/secret")"
        for last; do :; done
        case $last in --auth-key=file:*) cat "${last#--auth-key=file:}" >"$WORLD/k"; mv "$WORLD/k" "$WORLD/key-used" ;; esac
        while [ ! -e "$WORLD/up.exit" ]; do sleep 0.05; done
        exit "$(cat "$WORLD/up.exit")" ;;
    "down") ;;
    "logout") [ ! -e "$WORLD/logout-refused" ] ;;
    *) exit 8 ;;
esac
"""
TIMEOUT = '#!/bin/sh\nshift\nexec "$@"\n'        # macOS has none


def eventually(check, seconds: float = 15.0):
    end = time.monotonic() + seconds
    while True:
        value = check()
        if value or time.monotonic() > end:
            return value
        time.sleep(0.02)


class Remote:
    def __init__(self, base: Path):
        self.config, self.state, self.run, self.world, self.bin = (
            base / n for n in ("remote", "state", "run", "world", "bin"))
        for folder in (self.config, self.state, self.world, self.bin):
            folder.mkdir()
        for name, text in (("tailscale", TAILSCALE), ("tailscaled", TAILSCALED), ("timeout", TIMEOUT)):
            path = self.bin / name
            path.write_text(text, encoding="utf-8")
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        (self.world / "secret").write_text(LOGIN, encoding="utf-8")
        self.answers("NeedsLogin")
        self.process: subprocess.Popen | None = None
        self.output = ""
        self._number = 0

    # -- what Tailscale answers
    def answers(self, backend: str, url: str = "", domains=None, **more) -> None:
        """`tailscale status --json`, with the fields around ours that could confuse the reader."""
        status = {"Version": "1.106.6-1-tinvented", "TUN": False, "BackendState": backend, "AuthURL": url,
                  "TailscaleIPs": ["192.0.2.1"],
                  "Self": {"HostName": "x", "DNSName": "wrong.example-net" + ".ts.net.",
                           "BackendState": "Running", "AuthURL": "https://login.tailscale.com/a/wrong"},
                  "Health": ['  "BackendState": "Running",', '  "AuthURL": "https://evil.example/"'],
                  "CurrentTailnet": {"Name": "someone@example.com", "MagicDNSEnabled": True},
                  "CertDomains": domains, "ExtraRecords": None, "Peer": None, **more}
        temporary = self.world / "status.tmp"
        temporary.write_text(json.dumps(status, indent=2), encoding="utf-8")
        os.replace(temporary, self.world / "status.json")

    def set(self, name: str, text: str = "") -> None:
        temporary = self.world / f"{name}.tmp"
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, self.world / name)

    # -- the script
    def start(self, **env: str) -> None:
        environment = {"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}", "WORLD": str(self.world),
                       "REMOTE_DIR": str(self.config), "REMOTE_STATE": str(self.state),
                       "REMOTE_RUN": str(self.run), "REMOTE_TICK": "0.05", "REMOTE_BEAT": "3",
                       "REMOTE_PATIENCE": "400", **env}
        shell = os.environ.get("REMOTE_TEST_SHELL", "sh")
        self.process = subprocess.Popen([shell, str(SCRIPT)], env=environment, text=True,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def stop(self) -> int:
        if self.process and self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
        if self.process:
            self.output += self.process.communicate(timeout=20)[0]
            return self.process.returncode
        return 0

    def wants(self, on: bool, name: str = "aerarium", forget: bool = False, **more) -> str:
        """As control writes it (test_remote.py checks that the two agree)."""
        self._number += 1
        change = f"{self._number:016x}"
        data = {"version": 1, "change": change, "on": on, "name": name, "forget": forget, **more}
        self.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
        return change

    def write(self, text: str) -> None:
        temporary = self.config / "wanted.tmp"
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, self.config / "wanted.json")

    def status(self) -> dict:
        try:
            return json.loads((self.config / "status.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def reaches(self, state: str, **fields) -> dict:
        def there():
            found = self.status()
            return found if found.get("state") == state and all(
                found[k] == v for k, v in fields.items()) else None
        found = eventually(there)
        assert found, f"wanted {state} {fields}, found {self.status()}, calls {self.calls()}"
        return found

    def calls(self) -> list[str]:
        try:
            return (self.world / "calls").read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []

    def serving(self) -> dict:
        try:
            return json.loads((self.world / "serve.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    @property
    def daemon_alive(self) -> bool:
        return (self.world / "alive").exists()

    def turn_on(self) -> None:
        """Up to a working address."""
        self.answers("Running", domains=[ADDRESS])
        self.set("up.exit", "0")
        self.wants(True)
        self.reaches("active", address=ADDRESS)


@pytest.fixture
def remote(tmp_path):
    if os.name == "nt" or not shutil.which("sh"):
        pytest.skip("the script runs in a Linux container; this computer has no POSIX shell")
    found = Remote(tmp_path)
    yield found
    found.stop()
