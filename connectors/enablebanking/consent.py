"""Starting and completing a bank consent, as functions with plain errors.

The terminal command (`consenso`) and the settings page both use them. A failure is a
`ConsentError` with a code; the text Enable Banking sent is never kept, only its error code.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Literal
from urllib.parse import parse_qs, urlparse

import httpx

from core import settings
from core.i18n import t

from . import banks, consenso, quota
from .client import client, error_code

Code = Literal["denied", "expired_state", "bank_unknown", "redirect_not_allowed", "no_accounts",
               "wrong_bank", "credentials", "service"]
# How long, in all, a renewal may spend asking about the bank's old accounts.
PRUNE_SECONDS = 45.0

# Details of a `service` error that come from this program, each with a text in the catalogs.
OWN_DETAILS = ("NOT_RECORDED", "NOT_CONFIGURED", "NO_ANSWER", "SESSION_FILE")

_CODES: dict[str, Code] = {
    "ACCESS_DENIED": "denied",
    "WRONG_AUTHORIZATION_CODE": "expired_state",
    "EXPIRED_AUTHORIZATION_CODE": "expired_state",
    "ALREADY_AUTHORIZED": "expired_state",
    "REDIRECT_URI_NOT_ALLOWED": "redirect_not_allowed",
    "WRONG_ASPSP_PROVIDED": "bank_unknown",
    "NO_ACCOUNTS_ADDED": "no_accounts",
}


class ConsentError(Exception):
    """`code` says what happened; `detail` is an Enable Banking error code, an HTTP status or one
    of `OWN_DETAILS`, never a text from the provider."""

    def __init__(self, code: Code, detail: str = ""):
        super().__init__(f"{code} ({detail})" if detail else code)
        self.code = code
        self.detail = detail


def describe(error: ConsentError) -> str:
    """The error in words, in the language in use."""
    if error.detail in OWN_DETAILS:
        return t(f"enablebanking.consent.detail.{error.detail.lower()}")
    text = t(f"enablebanking.consent.error.{error.code}")
    return f"{text} ({error.detail})" if error.detail else text


@dataclass
class Started:
    url: str
    state: str
    valid_until: str


@dataclass
class Completed:
    bank: str
    accounts: int
    valid_until: str | None
    removed: int                    # old ids taken out of the file (`expired` ones included)
    # What the terminal command prints as well.
    before: int = 0
    after: int = 0
    expired: int = 0
    leaving: int = 0
    leaving_until: str | None = None
    backup: Path | None = None


# ------------------------------------------------------------------------- Enable Banking calls

def _call(method: str, path: str, **kwargs: Any) -> Any:
    """One call; the answer as a dict. Any failure is a `ConsentError`."""
    try:
        session = client()
    except Exception:  # noqa: BLE001 - application id or key missing, or a key that is not one
        raise ConsentError("service", "NOT_CONFIGURED") from None
    try:
        with session as c:
            answer = getattr(c, method)(path, **kwargs)
    except httpx.HTTPError:
        raise ConsentError("service", "NO_ANSWER") from None
    if answer.status_code not in (200, 201):
        code = error_code(answer)
        # No bank is involved in these two: a refusal is about the application id or its key.
        if path in ("/application", "/aspsps") and answer.status_code in (401, 403):
            raise ConsentError("credentials", code or f"HTTP {answer.status_code}")
        raise ConsentError(_CODES.get(code, "service"), code or f"HTTP {answer.status_code}")
    try:
        data = answer.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ConsentError("service", "NO_ANSWER")
    return data


def _dicts(value: Any) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def list_banks(country: str) -> list[dict]:
    """The banks Enable Banking lists for a country: name and country. Not a bank access."""
    country = country.strip().upper()
    found = _call("get", "/aspsps", params={"country": country})
    return [{"name": a["name"], "country": a.get("country") or country}
            for a in _dicts(found.get("aspsps")) if a.get("name")]


def redirect_urls() -> list[str]:
    """The redirect addresses registered in the application. Not a bank access."""
    urls = _call("get", "/application").get("redirect_urls")
    return [u for u in urls if isinstance(u, str)] if isinstance(urls, list) else []


def redirect_url() -> str:
    """Where the bank sends the browser back when the terminal command starts a consent."""
    from core import providers

    providers.registry()            # registers the setting
    return settings.get("ENABLEBANKING_REDIRECT_URL")


def _resolve(bank: str, country: str) -> dict:
    """The bank as Enable Banking lists it. "Name (CC)", our name for the same bank in a second
    country, is found under its own country."""
    def find(name: str, cc: str) -> dict | None:
        listed = list_banks(cc)
        return next((b for b in listed if b["name"].casefold() == name.casefold()), None) or next(
            (b for b in listed if banks._same(b["name"], name)), None)

    found = find(bank.strip(), country)
    ours = re.fullmatch(r"(.+) \(([A-Z]{2})\)(?: \d+)?", bank.strip())
    if found is None and ours:
        found = find(ours[1], ours[2])
    if found is None:
        raise ConsentError("bank_unknown")
    return found


def start(bank: str, country: str, redirect_url: str, state: str,
          days: int | None = None) -> Started:
    """Ask for the address where the user approves the access. Writes nothing."""
    aspsp = _resolve(bank, country)
    days = consenso.durata_giorni(banks.display_name(aspsp["name"])) if days is None else days
    until = (datetime.now(timezone.utc) + timedelta(days=days)).replace(microsecond=0)
    valid_until = until.isoformat().replace("+00:00", "Z")
    answer = _call("post", "/auth", json={
        "access": {"valid_until": valid_until}, "aspsp": aspsp, "state": state,
        "redirect_url": redirect_url, "psu_type": "personal"})
    url = answer.get("url")
    if not isinstance(url, str) or not url:
        raise ConsentError("service", "NO_ANSWER")
    return Started(url=url, state=state, valid_until=valid_until)


def extract_code(code_or_url: str) -> str:
    """The code, from itself or from the whole address the bank sent the browser to; "" if there
    is none. An address that carries an error raises it."""
    text = code_or_url.strip()
    if not text.lower().startswith("http"):
        return text
    query = parse_qs(urlparse(text).query)
    error = query.get("error", [""])[0]
    if error:
        raise ConsentError("denied" if error == "access_denied" else "service")
    return query.get("code", [""])[0]


def create_session(code_or_url: str) -> dict:
    """Exchange the code for a session: `session_id`, `uids`, `valid_until`, `bank` (its name as
    Enable Banking writes it, when the answer has it)."""
    code = extract_code(code_or_url)
    if not code:
        raise ConsentError("expired_state")
    data = _call("post", "/sessions", json={"code": code})
    accounts = _dicts(data.get("accounts"))
    uids = [a["uid"] for a in accounts if a.get("uid")]
    if not uids:                    # some answers carry the ids here
        uids = [a["uid"] for a in _dicts(data.get("accounts_data")) if a.get("uid")]
    session, access, aspsp = data.get("session"), data.get("access"), data.get("aspsp")
    session_id = data.get("session_id") or (session.get("session_id")
                                            if isinstance(session, dict) else None)
    return {"session_id": session_id, "uids": uids,
            "bank": aspsp.get("name") if isinstance(aspsp, dict) else None,
            "valid_until": access.get("valid_until") if isinstance(access, dict) else None}


def probe_account(uid: str) -> int | None:
    """HTTP status of an account (read only), None if there was no answer."""
    try:
        with client() as c:
            return c.get(f"/accounts/{uid}/balances").status_code
    except Exception:  # noqa: BLE001 - unknown is not "dead": the account is kept
        return None


# ------------------------------------------------------------------------------------ complete

def _read(path: Path) -> dict:
    try:
        state = consenso.carica(path)
    except (OSError, ValueError):
        state = None
    if not isinstance(state, dict):
        raise ConsentError("service", "SESSION_FILE")
    return state


def record_access(conn: Any, bank: str, kind: str, now: datetime) -> None:
    try:
        quota.record(conn, bank, kind, now)
    except quota.NotRecorded:
        raise ConsentError("service", "NOT_RECORDED") from None


def _same_bank(official: str, asked: str) -> bool:
    """`asked` may be our own "Name (CC)" for a bank connected in two countries."""
    ours = re.fullmatch(r"(.+) \([A-Z]{2}\)(?: \d+)?", asked)
    return banks._same(official, asked) or bool(ours) and banks._same(official, ours[1])


def _dead(uids: list[str], probe: Callable[[str], int | None], seconds: float) -> set[str]:
    """Those of `uids` the bank no longer knows, as far as `seconds` allow: an account not asked
    in time is not in the answer. The thread is left behind when the bank hangs; nothing waits
    for it and nothing reads what it finds later."""
    found: list[str] = []
    deadline = time.monotonic() + seconds

    def ask() -> None:
        for uid in uids:
            if time.monotonic() >= deadline:
                return
            try:
                found.extend(consenso.pota_uids_non_validi([uid], probe)[1])
            except Exception:  # noqa: BLE001 - unknown is not "dead"
                continue

    thread = threading.Thread(target=ask, name="probe", daemon=True)
    thread.start()
    thread.join(seconds)
    return set(found)


def complete(code: str, bank: str, country: str, path: Path, conn: Any, now: datetime, *,
             prune: bool = True, whole_file: bool = False,
             create: Callable[[str], dict] | None = None,
             probe: Callable[[str], int | None] | None = None) -> Completed:
    """Finish a consent and merge it into the session file; the other banks stay as they are.

    `code` is the code or the whole address. The access is recorded on `conn` (and committed)
    before the first call; if it cannot be, nothing is called. The code works once, so what it
    gave is saved at once, on the file as it is then (a renewal finished in the meantime is
    kept). Only after that is the bank asked about its old account ids, for `PRUNE_SECONDS` in
    all, and those it refuses are removed in a second write. If that part fails or runs out of
    time the old ids stay, and the consent is good. `prune=False` skips it.

    Only the renewed bank's own ids are asked about or removed. `whole_file=True`, for the
    terminal command alone, also cleans the rest: the accounts tied to no bank (older files) that
    no longer answer, and the expired ids of the other banks."""
    path = Path(path)
    if not extract_code(code):
        raise ConsentError("expired_state")
    before = _read(path)
    record_name, aspsp, _ = banks.place(before, bank, country)
    record_access(conn, banks.slugs(before).get(record_name) or record_name, "consent", now)

    session = (create or create_session)(code)
    new_ids = session.get("uids") or []
    if not new_ids:
        raise ConsentError("no_accounts")
    official = session.get("bank")
    if isinstance(official, str) and official.strip():
        if not _same_bank(official, aspsp):
            raise ConsentError("wrong_bank")
        if banks._same(official, bank):
            bank = official         # "example bank" typed in the terminal is "Example Bank"

    old: list[str] = []
    try:
        with consenso.blocca(path):
            state = _read(path)
            total = len(state.get("account_uids") or [])
            record_name, aspsp, country = banks.place(state, bank, country)
            state, expired = consenso.scarta_uscite_scadute(
                state, now, None if whole_file else record_name)
            if prune:
                loose = set() if whole_file else set(banks.unassigned(state))
                old = [u for u in consenso.uids_da_sondare(state, record_name)
                       if u not in loose and u not in new_ids]
            shared = set(old) & set(banks.unassigned(state))
            merged = consenso.unisci_sessione(
                state, banca=record_name, paese=country, session_id=session.get("session_id"),
                uids=new_ids, valid_until=session.get("valid_until"), oggi=now)
            merged["banche"][record_name]["aspsp"] = aspsp
            backup = consenso.salva_con_backup(path, merged, oggi=now)
    except OSError:                 # not writable, disk full, or the lock never came free
        raise ConsentError("service", "SESSION_FILE") from None

    if shared:
        # An older file: these may belong to any bank, so it is one more access. If it cannot be
        # recorded they are kept, unasked.
        try:
            quota.record(conn, banks.UNASSIGNED, "consent", now)
        except quota.NotRecorded:
            old = []
    dead = _dead(old, probe or probe_account, PRUNE_SECONDS) if old else set()
    if dead:
        try:
            with consenso.blocca(path):
                state = _read(path)
                record = state["banche"][record_name]
                leaving_now = (record.get("in_uscita") or {}).get("account_uids") or []
                dead &= {*leaving_now, *(banks.unassigned(state) if whole_file else ())}
                dead -= set(record.get("account_uids") or [])
                consenso._togli_uids(state, dead)
                consenso.scrivi(path, state)        # the copy made above still has them
                merged = state
        except (OSError, ConsentError, KeyError, AttributeError, TypeError):
            dead = set()            # the consent is saved: old ids left behind only get skipped
    leaving = merged["banche"][record_name].get("in_uscita") or {}
    return Completed(
        bank=record_name, accounts=len(new_ids), valid_until=session.get("valid_until"),
        removed=len(dead) + len(expired), before=total, after=len(merged["account_uids"]),
        expired=len(expired), leaving=len(leaving.get("account_uids") or []),
        leaving_until=leaving.get("valid_until"), backup=backup)
