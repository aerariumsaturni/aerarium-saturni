"""Remote access: what the page wants, and what the `tailscale` service says it did.

Two files in `config/remote/`, the only part of `config/` the service can see. This module writes
`wanted.json`; `remote/tailscale.sh` applies it and writes `status.json`. The auth key travels in a
third file that the script erases as soon as it has read it; `watch` deletes one nobody takes.

Everything read back is checked again here: the service faces the network, so its answer is not
trusted to be a safe address or a known word.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import secrets
import stat
import threading
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from control.errors import ApiError
from core import overrides, settings

log = logging.getLogger("control")

FOLDER = "remote"
DEFAULT_NAME = "aerarium"
STALE_SECONDS = 120         # the script gives a sign of life every 30 seconds
MAX_BYTES = 4096
KEY_SECONDS = 60            # the script takes a key within a few seconds
WATCH_SECONDS = 5.0

_NAME = re.compile(r"(?!-)[a-z0-9-]{1,63}(?<!-)")
_KEY = re.compile(r"tskey-auth-[A-Za-z0-9_-]{1,200}")
_CHANGE = re.compile(r"[0-9a-f]{16}")
_LOGIN_URL = re.compile(r"https://login\.tailscale\.com/[A-Za-z0-9/_-]{1,170}")
_ADDRESS = re.compile(r"[a-z0-9-]{1,63}\.[a-z0-9-]{1,63}\.ts\.net")
_STATES = {"off", "starting", "login", "approval", "https", "active"}
_ERRORS = {"auth_key", "no_answer", "serve", "not_removed", "wanted"}

_changing = threading.Lock()


def _folder() -> Path:
    return overrides.CONFIG_DIR / FOLDER


def _matches(pattern: re.Pattern[str], value: Any) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _read(name: str) -> tuple[dict[str, Any], float]:
    """A small JSON object and its time; `{}` when it is not one. The service could have put a
    link or a pipe there: only a plain file is opened."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        with os.fdopen(os.open(_folder() / name, flags), "rb") as handle:
            found = os.fstat(handle.fileno())
            if not stat.S_ISREG(found.st_mode) or found.st_size > MAX_BYTES:
                return {}, 0.0
            data = json.loads(handle.read(MAX_BYTES))
    except (OSError, ValueError, RecursionError):
        return {}, 0.0
    return (data if isinstance(data, dict) else {}), found.st_mtime


def _wanted() -> dict[str, Any]:
    data, _ = _read("wanted.json")
    if not _matches(_CHANGE, data.get("change")) or not _matches(_NAME, data.get("name")):
        return {"change": "none", "on": False, "name": DEFAULT_NAME}
    return {"change": data["change"], "on": data.get("on") is True, "name": data["name"]}


def _alive(status: dict[str, Any], written: float) -> bool:
    return bool(status) and time.time() - written < STALE_SECONDS


def view(host: str) -> dict[str, Any]:
    """What the page shows. `host` is the name in the browser's address bar."""
    wanted = _wanted()
    status, written = _read("status.json")
    running = _alive(status, written)
    state = status.get("state") if status.get("state") in _STATES else "starting"
    address = status.get("address") if _matches(_ADDRESS, status.get("address")) else None
    login_url = status.get("login_url") if _matches(_LOGIN_URL, status.get("login_url")) else None
    error = status.get("error") if status.get("error") in _ERRORS else None

    if not running:
        state = "not_running"
    elif status.get("change") == "damaged":              # the script refused the file: it is off
        state, error, wanted["on"] = "off", "wanted", False
    elif status.get("change") != wanted["change"]:       # the script has not seen it yet
        state, error = ("starting" if wanted["on"] else "stopping"), None
    if state == "active" and address is None or state == "login" and login_url is None:
        state = "starting"
    try:
        base_url = settings.get("APP_BASE_URL") or ""
    except ValueError:
        base_url = ""
    try:
        protected = bool(settings.get("DASHBOARD_LOGIN_REQUIRED"))
    except ValueError:                  # `web` asks for the password then (control/app.py)
        protected = True
    return {
        "state": state, "on": wanted["on"], "name": wanted["name"], "error": error,
        "address": address if state == "active" else None,
        "login_url": login_url if state == "login" else None,
        "known": status.get("known") is True,
        # Opened through a Tailscale that is not ours: the one of the computer itself.
        "managed_outside": (host.endswith(".ts.net") and not wanted["on"]
                            and state in ("off", "not_running")),
        "base_url": base_url,
        # Whether whoever reaches the address needs the password to see the dashboard.
        "dashboard_protected": protected,
    }


def _write(on: bool, name: str, forget: bool = False) -> None:
    """In the exact layout remote/tailscale.sh reads: one field on each line."""
    overrides.write_atomic(_folder() / "wanted.json", {
        "version": 1, "change": secrets.token_hex(8), "on": on, "name": name, "forget": forget})


def _write_key(key: str) -> None:
    path = _folder() / "authkey"
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
        handle.write(key + "\n")


def _drop_key() -> None:
    with contextlib.suppress(FileNotFoundError):
        (_folder() / "authkey").unlink()


def expire_key(starting: bool = False) -> None:
    """Delete a key the service has not taken: the service is not running, or the time is up.
    A service that has just crashed still looks alive when the key is written. When control
    starts, whatever is there was left behind. Without its key the login goes on with the link."""
    path = _folder() / "authkey"
    with _changing:
        try:
            age = abs(time.time() - path.lstat().st_mtime)  # abs: the clock may have been set back
        except FileNotFoundError:
            return
        if starting or age > KEY_SECONDS or not _alive(*_read("status.json")):
            _drop_key()
            log.warning("deleted a Tailscale auth key that the remote access service had not taken")


async def watch(off_loop: Callable[..., Awaitable[Any]]) -> None:
    """Runs as long as control does."""
    said = False
    while True:
        await asyncio.sleep(WATCH_SECONDS)
        try:
            await off_loop(expire_key)
            said = False
        except OSError as exc:
            if not said:
                log.error("config/remote/authkey cannot be deleted (%s)", type(exc).__name__)
            said = True


def _need_service(host: str) -> None:
    """Nothing is asked of a service that is not there: it would happen by surprise, later."""
    if view(host)["state"] == "not_running":
        raise ApiError("remote_not_running")


def change(on: bool, name: str | None, key: str | None, host: str,
           confirm: Callable[[], None]) -> None:
    """Turn it on or off. `confirm` raises if the session has ended."""
    if name is not None and not _matches(_NAME, name):
        raise ApiError("bad_machine_name")
    if key is not None and not _matches(_KEY, key):
        raise ApiError("bad_auth_key")
    with _changing:
        if on:
            _need_service(host)
        confirm()
        try:
            if on and key is not None:
                _write_key(key)
            else:
                _drop_key()
            _write(on, name or _wanted()["name"])
        except OSError as exc:
            with contextlib.suppress(OSError):
                _drop_key()
            log.error("config/remote cannot be written (%s)", type(exc).__name__)
            raise ApiError("remote_not_saved") from None
    log.info("remote access turned %s", "on" if on else "off")


def logout(host: str, confirm: Callable[[], None]) -> None:
    """Turn it off and take this machine out of the user's Tailscale account."""
    with _changing:
        _need_service(host)
        confirm()
        try:
            _drop_key()
            _write(False, _wanted()["name"], forget=True)
        except OSError as exc:
            log.error("config/remote cannot be written (%s)", type(exc).__name__)
            raise ApiError("remote_not_saved") from None
    log.info("remote access turned off, and this machine leaves the Tailscale account")
