"""Banks of the consent session file: names, slugs and which account ids belong to each.

A bank is one record of `banche`, under its display name. The slug is what the settings page, the
`--bank` option and the log of accesses use; it is unique within a session file.

Rule for two records that would clash: the same bank name in a second country, or another bank
whose name gives a slug already taken, is stored as "Name (CC)". Its record keeps Enable
Banking's own name under `aspsp`, so a renewal finds the bank and the record again.
"""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from typing import Iterable

from .uscita import uids_attivi

SLUG_LENGTH = 40          # as `jobs/run_ingestion.py` and `scheduler/requests.py` accept
UNASSIGNED = "unassigned"   # accounts of older files, tied to no bank
BANKS_OFF = "ENABLEBANKING_BANKS_OFF"

# Names other modules look for in accounts.institution (`revolutcsv`, `buddybankpdf`, the PayPal
# steps): however they were typed when connecting, they are stored like this.
_FIXED_NAMES = {"revolut": "Revolut", "buddybank": "Buddy Bank", "paypal": "PayPal"}


def display_name(name: str) -> str:
    """The name as stored in `accounts.institution`."""
    name = " ".join(name.split())
    return _FIXED_NAMES.get(name.casefold().replace(" ", ""), name)


def slug(name: str) -> str:
    """`Buddy Bank` -> `buddy-bank`. At most 40 of `a-z 0-9 -`; a slug is its own slug. A name
    that is too long, or has no Latin letter, gets a short hash instead of what is lost."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    digest = hashlib.sha256(name.strip().casefold().encode("utf-8")).hexdigest()[:8]
    if not text:
        return f"bank-{digest}"
    if len(text) > SLUG_LENGTH:
        return f"{text[:SLUG_LENGTH - 9].rstrip('-')}-{digest}"
    return text


def _records(state: dict) -> dict[str, dict]:
    records = state.get("banche")
    if not isinstance(records, dict):
        return {}
    return {name: rec for name, rec in records.items() if isinstance(rec, dict)}


def slugs(state: dict) -> dict[str, str]:
    """Bank name -> slug, unique. In a file that already holds two names with one slug, the
    later ones get `-2`, `-3`."""
    found: dict[str, str] = {}
    taken = {UNASSIGNED}
    for name in _records(state):
        base = candidate = slug(name)
        n = 2
        while candidate in taken:
            candidate = f"{base[:SLUG_LENGTH - 4]}-{n}"
            n += 1
        taken.add(candidate)
        found[name] = candidate
    return found


def bank_of(state: dict) -> dict[str, str]:
    """Account id -> bank name, for the ids tied to a bank (also those of a consent already
    replaced, on their way out)."""
    found: dict[str, str] = {}
    for name, rec in _records(state).items():
        leaving = rec.get("in_uscita")
        old = leaving.get("account_uids") if isinstance(leaving, dict) else None
        for uid in [*(rec.get("account_uids") or []), *(old or [])]:
            if uid:
                found.setdefault(uid, name)
    return found


def unassigned(state: dict) -> list[str]:
    """Account ids tied to no bank (files written before `banche`)."""
    known = bank_of(state)
    return [u for u in state.get("account_uids") or [] if u and u not in known]


def _same(one: str, other: str) -> bool:
    return display_name(one).casefold() == display_name(other).casefold()


def place(state: dict, bank: str, country: str) -> tuple[str, str, str]:
    """Where the consent of `bank` in `country` goes: (record name, Enable Banking's name,
    country). An existing record means a renewal; otherwise a name whose slug is free.

    `bank` is a record name or the name in Enable Banking's list: when they differ only in
    spelling ("Buddybank", stored as "Buddy Bank") the latter is returned to be kept."""
    records = _records(state)
    bank, country = " ".join(bank.split()), country.strip().upper()
    record = records.get(bank)
    if record and record.get("aspsp") and not _same(record["aspsp"], bank):
        return bank, record["aspsp"], record.get("paese") or country   # our own "Name (CC)"
    same = [name for name, rec in records.items() if _same(rec.get("aspsp") or name, bank)]
    same.sort(key=lambda name: name != bank)            # stable: the exact name first
    for wanted in (country, ""):
        for name in same:
            if str(records[name].get("paese") or "").upper() == wanted:
                kept = records[name].get("aspsp") or name
                known = bank.casefold() in (name.casefold(), kept.casefold())
                return name, kept if known else bank, country
    taken = {UNASSIGNED, *slugs(state).values()}
    name = display_name(bank)
    candidate, n = name, 1
    while slug(candidate) in taken:
        candidate = f"{name} ({country})" if n == 1 else f"{name} ({country}) {n}"
        n += 1
    return candidate, bank, country


def country_of(state: dict, bank: str) -> str | None:
    """The country recorded for `bank`, however the name is spelled."""
    records = _records(state)
    if bank in records:
        return records[bank].get("paese")
    return next((rec.get("paese") for name, rec in records.items() if _same(name, bank)), None)


def _match_off(state: dict, others: Iterable[str] = ()) -> tuple[set[str | None], list[str]]:
    """Names switched off (None: the accounts tied to no bank), entries that match nothing."""
    names = dict(_records(state))
    for other in others:
        if not any(_same(name, other) for name in names):
            names[other] = {}
    known = slugs({"banche": names})
    off: set[str | None] = set()
    unknown: list[str] = []
    for entry in os.environ.get(BANKS_OFF, "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        if entry.casefold() == UNASSIGNED:
            off.add(None)
            continue
        # The most precise match wins: the slug in this file (what the page writes), the name
        # itself, another spelling.
        hits = ([n for n, s in known.items() if s == entry]
                or [n for n in known if n.casefold() == entry.casefold()]
                or [n for n, s in known.items() if s == slug(entry)]
                or [n for n in known if slug(display_name(n)) == slug(display_name(entry))])
        if not hits:
            unknown.append(entry)
        off.update(n for n in known if any(_same(n, hit) for hit in hits))
    return off, unknown


def switched_off(state: dict, others: Iterable[str] = ()) -> set[str | None]:
    """Names of the banks in `ENABLEBANKING_BANKS_OFF`, which no run calls. An entry is a slug or
    a name, in any spelling. `others`: bank names to consider besides the file's (stored
    accounts). None in the result stands for the accounts tied to no bank."""
    return _match_off(state, others)[0]


def unknown_off(state: dict) -> int:
    """How many entries of the setting match no bank of the file."""
    return len(_match_off(state)[1])


def off_after(state: dict, changed: str, off: bool) -> list[str]:
    """The items of `ENABLEBANKING_BANKS_OFF` once the bank with slug `changed` (or `UNASSIGNED`)
    is switched. Banks are written by slug; entries that match no bank stay as they are."""
    known = slugs(state)
    names, unknown = _match_off(state)
    current = {UNASSIGNED if name is None else known[name] for name in names}
    if off:
        current.add(changed)
    else:
        # one entry can switch off two spellings of the same name: they come back together
        name = next((n for n, s in known.items() if s == changed), None)
        current -= {changed, *(s for n, s in known.items() if name and _same(n, name))}
    return sorted(current - {UNASSIGNED}) + [UNASSIGNED] * (UNASSIGNED in current) + unknown


def active(state: dict) -> list[str]:
    """Slugs of the banks a run would call now, `UNASSIGNED` last."""
    names, known, off = bank_of(state), slugs(state), switched_off(state)
    called = {names.get(uid) for uid in uids_attivi(state)} - off
    return [s for n, s in known.items() if n in called] + [UNASSIGNED] * (None in called)
