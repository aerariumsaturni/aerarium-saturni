"""Connecting or renewing a bank from the page.

1. `start` asks Enable Banking for the address of the approval and keeps a random `state` here,
   in memory, for 15 minutes.
2. The bank sends the browser back with that `state` and a code. `complete` needs no login: the
   approval often ends in another browser of the phone. The `state` alone lets it finish that one
   approval, once. It is removed when its turn has come and before anything is called.

Everything here runs on the event loop, so taking a `state` cannot happen twice."""

from __future__ import annotations

import re
import secrets
import time
import unicodedata
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from control.auth import AuthError
from control.child import Child
from control.errors import ApiError
from core import settings

CALLBACK = "/settings/connectors/callback"
PENDING_SECONDS = 15 * 60
MAX_PENDING = 10
GUESSES, GUESS_SECONDS = 10, 60.0       # unknown states accepted per minute
CACHE_SECONDS = 24 * 3600
MAX_COUNTRIES = 5                       # a large country lists over a thousand names
MAX_NAME = 200
LIST_SECONDS, START_SECONDS, COMPLETE_SECONDS = 90.0, 180.0, 300.0


@dataclass(frozen=True)
class _Pending:
    bank: str
    country: str
    created: float
    generation: str             # of the password in force: a reset ends the approvals too


def country_code(text: str) -> str:
    if not re.fullmatch(r"[A-Za-z]{2}", text):
        raise ApiError("bad_country")
    return text.upper()


def _fold(text: str) -> str:
    """Without accents or case, to search."""
    kept = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in kept if not unicodedata.combining(ch)).casefold()


def _callback() -> str | None:
    """The page that finishes by itself: only on https, as Enable Banking asks."""
    try:
        base = settings.get("APP_BASE_URL") or ""
    except ValueError:
        return None
    try:
        parts = urlsplit(base)
        host, _ = parts.hostname, parts.port        # reading a wrong port raises
    except ValueError:
        return None
    if parts.scheme != "https" or not host:
        return None
    return f"https://{parts.netloc.rpartition('@')[2]}{CALLBACK}"


def _query(url: str) -> dict[str, str]:
    """`state`, `code` and `error` of the full address the bank sent the browser to."""
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
        query = parse_qs(parts.query, max_num_fields=50)
    except ValueError:
        raise ApiError("need_full_address") from None
    found = {name: query.get(name, []) for name in ("state", "code", "error")}
    if (parts.scheme not in ("http", "https") or not host or len(found["state"]) != 1
            or len(found["code"]) > 1):
        raise ApiError("need_full_address")
    return {name: values[0] for name, values in found.items() if values}


class Banks:
    def __init__(self, child: Child, clock: Callable[[], float] = time.monotonic):
        self._child, self._clock = child, clock
        self._lists: OrderedDict[str, tuple[float, tuple[str, ...]]] = OrderedDict()
        self._pending: OrderedDict[str, _Pending] = OrderedDict()
        self._guesses: deque[float] = deque()

    async def search(self, country: str, text: str) -> list[dict[str, str]]:
        """The banks Enable Banking lists for a country, those whose name contains `text`."""
        kept = self._lists.get(country)
        if kept is None or self._clock() - kept[0] >= CACHE_SECONDS:
            found = await self._child.run("list-banks", {"country": country}, LIST_SECONDS)
            kept = (self._clock(), tuple(found["banks"]))
            self._lists[country] = kept
            self._lists.move_to_end(country)
            while len(self._lists) > MAX_COUNTRIES:
                self._lists.popitem(last=False)
        wanted = _fold(text.strip())
        return [{"name": name, "country": country} for name in kept[1] if wanted in _fold(name)]

    # -- the approval

    async def start(self, bank: str, country: str, generation: str) -> dict[str, Any]:
        state = secrets.token_urlsafe(32)
        found = await self._child.run("consent-start", {
            "bank": bank, "country": country, "state": state, "automatic": _callback(),
            "paste": settings.get("ENABLEBANKING_REDIRECT_URL")}, START_SECONDS)
        if found["url"]:
            self._pending[state] = _Pending(bank, country, self._clock(), generation)
            while len(self._pending) > MAX_PENDING:
                self._pending.popitem(last=False)
        return {"url": found["url"], "return": "automatic" if found["automatic"] else "paste",
                "redirect_url": found["redirect_url"],
                "redirect_registered": found["redirect_registered"],
                "suggested_redirect_url": found["suggested"]}

    def _look(self, state: str, generation: str) -> _Pending:
        """The approval `state` belongs to. Used, expired and invented ones cannot be told apart,
        and only so many per minute are looked at; a real one always is."""
        pending = self._pending.get(state)
        now = self._clock()
        if pending is not None:
            if now - pending.created <= PENDING_SECONDS and pending.generation == generation:
                return pending
            del self._pending[state]
        while self._guesses and now - self._guesses[0] >= GUESS_SECONDS:
            self._guesses.popleft()
        if len(self._guesses) >= GUESSES:
            raise AuthError("too_many_attempts", 429,
                            retry_after=int(GUESS_SECONDS - (now - self._guesses[0])) + 1)
        self._guesses.append(now)
        raise ApiError("expired_state")

    async def complete(self, url: str, generation: Callable[[], str]) -> dict[str, Any]:
        """Finish the approval: `{bank, accounts, consent_until}`. `generation` reads the one of
        the password in force."""
        query = _query(url)
        state = query["state"]
        self._look(state, generation())
        if "error" in query or not query.get("code"):
            del self._pending[state]
            raise ApiError("denied" if "error" in query else "expired_state")
        # The turn first, then the state: if the service is busy nothing was tried, and the same
        # address still works, within its 15 minutes. Looked up again: the wait lets others in.
        async with self._child.slot():
            pending = self._look(state, generation())
            del self._pending[state]
            return await self._child.run_in_slot("consent-complete", {
                "url": url.strip(), "bank": pending.bank, "country": pending.country},
                COMPLETE_SECONDS)
