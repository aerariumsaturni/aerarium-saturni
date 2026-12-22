"""Rules that tie settings to each other, or to the request that changes them.

`core.settings` checks one value at a time. A rule here sees every value as it will be after the
change, and answers with the field to correct. To add one: a function and a line in `RULES`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Collection, Mapping

from analytics.valuta import ValutaNonAmmessa, risolvi_ccy
from control.hosts import host_allowed
from core.i18n import t


@dataclass(frozen=True)
class Change:
    touched: Collection[str]        # the keys the request names
    after: Mapping[str, str]        # what each key of the rule will read as
    host: str                       # the host the user has in the address bar
    lang: str


def _first_currency_is_offered(change: Change) -> dict[str, str]:
    """The dashboard API answers 400 to everything when it is not. Same function as the API."""
    try:
        risolvi_ccy(None, change.after)
        return {}
    except ValutaNonAmmessa:
        if "DISPLAY_CCY_DEFAULT" in change.touched:
            return {"DISPLAY_CCY_DEFAULT": t("control.invalid.currency_not_offered", change.lang)}
        return {"DISPLAY_CCY_ALLOWED": t("control.invalid.currency_list_lacks_first", change.lang)}


def _user_keeps_the_page(change: Change) -> dict[str, str]:
    if host_allowed(change.host, change.after["APP_BASE_URL"]):
        return {}
    return {"APP_BASE_URL": t("control.invalid.excludes_you", change.lang, host=change.host)}


def _encryption_has_its_key(change: Change) -> dict[str, str]:
    """`backup.sh` encrypts with a file that only `.env` and a mount can give. Without it every
    backup fails after the dumps are written, and they stay there unencrypted."""
    if change.after["BACKUP_GPG_RECIPIENT"] and not change.after["BACKUP_GPG_PUBKEY_FILE"]:
        return {"BACKUP_GPG_RECIPIENT": t("control.invalid.no_backup_key", change.lang)}
    return {}


# (the keys it reads, the check). It runs when the request touches one of the keys.
RULES: tuple[tuple[tuple[str, ...], Callable[[Change], dict[str, str]]], ...] = (
    (("DISPLAY_CCY_DEFAULT", "DISPLAY_CCY_ALLOWED"), _first_currency_is_offered),
    (("APP_BASE_URL",), _user_keeps_the_page),
    (("BACKUP_GPG_RECIPIENT", "BACKUP_GPG_PUBKEY_FILE"), _encryption_has_its_key),
)


def broken(touched: Collection[str], read_after: Callable[[str], str], host: str,
           lang: str) -> dict[str, str]:
    """`{key: text}` for every rule the change would break."""
    problems: dict[str, str] = {}
    for keys, check in RULES:
        if set(keys) & set(touched):
            problems.update(check(Change(touched, {k: read_after(k) for k in keys}, host, lang)))
    return problems
