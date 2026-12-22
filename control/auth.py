"""Password, one-time setup code, sessions and throttle of the control service.

- `config/admin.json` (mode 600) holds the salted scrypt hash and a random `generation`. A
  session is valid only while the file still has the generation it was opened with, so removing
  the password (`cli reset-password`, another process) ends every session at the next request.
- A file that exists but cannot be used is `unreadable`, never "no password": a damaged file must
  not let the next visitor claim the page.
- While there is no password, a random setup code is printed to the log. Only someone who can
  read the log can choose the password.
- Password and code share one throttle. It is global: every request arrives from `web`, so there
  is no address to tell callers apart. Attempts are handled one at a time and counted before they
  are checked, so parallel guesses cannot slip past it.

No web framework here: `cli reset-password` and `doctor` import this module.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import math
import os
import secrets
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from control import language
from core import filelock, overrides
from core.i18n import t

log = logging.getLogger("control")

FILE = "admin.json"
LOCK_FILE = "admin.lock"
LOCK_TIMEOUT_SECONDS = 10.0
VERSION = 1
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
SALT_BYTES = 16
HASH_BYTES = 64
MIN_PASSWORD = 10
MAX_PASSWORD = 1024
# No 0/O, 1/I/L: the code is read from a terminal and typed, often on a phone.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
SESSION_SECONDS = 12 * 3600
MAX_SESSIONS = 100


class AuthError(Exception):
    """A refused request. `code` names the text (`control.error.<code>`); it never holds input."""

    def __init__(self, code: str, status: int, retry_after: int | None = None):
        super().__init__(code)
        self.code, self.status, self.retry_after = code, status, retry_after


# --------------------------------------------------------------------------------- the file

@dataclass(frozen=True)
class Admin:
    state: Literal["absent", "set", "unreadable"]
    salt: bytes = b""
    digest: bytes = b""
    generation: str = ""


ABSENT, UNREADABLE = Admin("absent"), Admin("unreadable")


def _folder(folder: Path | None) -> Path:
    return Path(folder) if folder is not None else overrides.CONFIG_DIR


def read_admin(folder: Path | None = None) -> Admin:
    """The stored password. `absent` only when the system says there is no such file; anything
    else that is not a complete record (a dangling link included) is `unreadable`."""
    path = _folder(folder) / FILE
    try:
        os.lstat(path)
    except FileNotFoundError:
        return ABSENT
    except OSError:
        return UNREADABLE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["version"] != VERSION or data["scrypt"] != SCRYPT:
            return UNREADABLE
        salt, digest = bytes.fromhex(data["salt"]), bytes.fromhex(data["hash"])
        generation = data["generation"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return UNREADABLE
    if (len(salt) != SALT_BYTES or len(digest) != HASH_BYTES
            or not isinstance(generation, str) or len(generation) < 16):
        return UNREADABLE
    return Admin("set", salt, digest, generation)


def _hash(password: str, salt: bytes) -> bytes:
    # The same password typed on two systems may arrive composed or decomposed: normalize.
    text = unicodedata.normalize("NFKC", password).encode("utf-8", "surrogatepass")
    return hashlib.scrypt(text, salt=salt, dklen=HASH_BYTES, **SCRYPT)


def create_admin(password: str, folder: Path | None = None) -> Admin:
    """Store the first password. `FileExistsError` if a file is there, whatever it holds."""
    base = _folder(folder)
    salt = secrets.token_bytes(SALT_BYTES)
    admin = Admin("set", salt, _hash(password, salt), secrets.token_hex(16))
    with filelock.exclusive(base / LOCK_FILE, LOCK_TIMEOUT_SECONDS):
        if read_admin(base).state != "absent":
            raise FileExistsError(FILE)
        overrides.write_atomic(base / FILE, {
            "version": VERSION, "scrypt": SCRYPT, "salt": salt.hex(),
            "hash": admin.digest.hex(), "generation": admin.generation})
    return admin


def remove_admin(folder: Path | None = None) -> bool:
    """Delete the stored password, readable or not; False if there was none. `OSError` (or
    `TimeoutError`) if it cannot be done."""
    base = _folder(folder)
    if read_admin(base).state == "absent":
        return False
    with filelock.exclusive(base / LOCK_FILE, LOCK_TIMEOUT_SECONDS):
        try:
            os.unlink(base / FILE)
        except FileNotFoundError:
            return False
    return True


# ----------------------------------------------------------------------------- the throttle

class Throttle:
    """After `FREE` failures in a row every attempt has to wait: 5 s, then double, at most 5
    minutes. Refused attempts do not count, so knocking on the door never makes it longer."""

    FREE = 5
    FIRST_WAIT = 5.0
    MAX_WAIT = 300.0

    def __init__(self, clock: Callable[[], float]):
        self._clock = clock
        self._failures = 0
        self._until = self._clock()

    def wait(self) -> int:
        """Whole seconds still to wait, 0 when an attempt is allowed."""
        return max(0, math.ceil(self._until - self._clock()))

    def count(self) -> None:
        self._failures += 1
        beyond = self._failures - self.FREE
        if beyond >= 0:
            self._until = self._clock() + min(self.MAX_WAIT, self.FIRST_WAIT * 2 ** min(beyond, 10))

    def reset(self) -> None:
        self._failures = 0
        self._until = self._clock()


# --------------------------------------------------------------------------------- the login

def _token_key(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).digest()


def _clean_code(code: str) -> bytes:
    kept = "".join(ch for ch in code if ch != "-" and not ch.isspace())
    return kept.upper().encode("utf-8", "surrogatepass")


class Auth:
    """Lives on one event loop; only the hashing (and the write that follows it) leaves it."""

    def __init__(self, folder: Path | None = None, clock: Callable[[], float] = time.monotonic):
        self._folder = folder
        self._clock = clock
        self._throttle = Throttle(clock)
        self._sessions: dict[bytes, tuple[str, float]] = {}   # hash -> (generation, expiry)
        self._code: str | None = None
        self._warned = False
        self._attempt = asyncio.Lock()
        # One worker: scrypt takes 16 MB and a full core, and must run once at a time even if
        # the request that started it has been cancelled.
        self._hasher = ThreadPoolExecutor(max_workers=1, thread_name_prefix="scrypt")

    # -- the state of the file

    def refresh(self) -> Admin:
        """Read the file and follow it: with no password there is a setup code (printed when it
        is made), and what belonged to a removed password is dropped."""
        admin = read_admin(self._folder)
        if admin.state == "absent":
            if self._code is None:
                self._sessions.clear()
                self._throttle.reset()     # a fresh code: guesses at the old secret do not count
                self._code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
                log.warning(t("control.log.setup_code", language(), code=self._code))
        else:
            self._code = None
        if admin.state == "unreadable":
            if not self._warned:
                log.error(t("control.log.unreadable", language()))
            self._warned = True
        else:
            self._warned = False
        return admin

    # -- sessions

    def _open_session(self, admin: Admin) -> str:
        now = self._clock()
        self._sessions = {k: s for k, s in self._sessions.items() if s[1] > now}
        while len(self._sessions) >= MAX_SESSIONS:
            self._sessions.pop(next(iter(self._sessions)))
        token = secrets.token_urlsafe(32)
        self._sessions[_token_key(token)] = (admin.generation, now + SESSION_SECONDS)
        return token

    def is_open(self, token: str | None) -> bool:
        """Whether `token` is a live session of the password stored right now."""
        session = self._sessions.get(_token_key(token)) if token else None
        if session is None:
            return False
        admin = read_admin(self._folder)
        return (admin.state == "set" and hmac.compare_digest(session[0], admin.generation)
                and self._clock() < session[1])

    def close_session(self, token: str | None) -> None:
        if token:
            self._sessions.pop(_token_key(token), None)

    # -- attempts

    def _count_attempt(self) -> None:
        """Refuse while the throttle says so, else count this attempt as a failure at once; a
        success resets the count. Counting first covers a request cancelled half-way."""
        wait = self._throttle.wait()
        if wait:
            raise AuthError("too_many_attempts", 429, retry_after=wait)
        self._throttle.count()

    async def setup(self, code: str, password: str) -> str:
        """Store the first password; returns a session token."""
        async with self._attempt:
            admin = self.refresh()
            if admin.state != "absent":
                raise AuthError("unreadable" if admin.state == "unreadable"
                                else "already_configured", 409)
            if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
                raise AuthError("bad_password_length", 422)
            self._count_attempt()
            if not hmac.compare_digest(_clean_code(code), (self._code or "").encode()):
                log.warning("setup refused: wrong setup code")
                raise AuthError("wrong_code", 401)
            self._throttle.reset()
            try:
                admin = await asyncio.get_running_loop().run_in_executor(
                    self._hasher, create_admin, password, self._folder)
            except FileExistsError:
                raise AuthError("already_configured", 409) from None
            except OSError as exc:         # the code stays valid: nothing was stored
                log.error("the password could not be saved (%s)", type(exc).__name__)
                raise AuthError("cannot_save", 500) from None
            self._code = None
            log.info("the password was set")
            return self._open_session(admin)

    async def login(self, password: str) -> str:
        async with self._attempt:
            admin = self.refresh()
            if admin.state != "set":
                raise AuthError("unreadable" if admin.state == "unreadable"
                                else "not_configured", 409)
            self._count_attempt()
            matches = False
            if len(password) <= MAX_PASSWORD:
                digest = await asyncio.get_running_loop().run_in_executor(
                    self._hasher, _hash, password, admin.salt)
                matches = hmac.compare_digest(digest, admin.digest)
            if not matches:
                log.warning("login refused: wrong password")
                raise AuthError("wrong_password", 401)
            self._throttle.reset()
            return self._open_session(admin)

    async def watch(self, seconds: float = 2.0) -> None:
        """Follow the file while the service runs, so that a password removed from the terminal
        prints a new setup code even if nobody has the page open."""
        while True:
            await asyncio.sleep(seconds)
            with contextlib.suppress(Exception):
                self.refresh()
