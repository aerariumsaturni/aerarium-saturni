"""The language the API answers in, and the few texts that are looked up by name.

`APP_LANGUAGE` is read at every call, not at import: the settings page changes it and the API
picks the new value at the next request (`core.overrides.apply()` runs before each one).
Category names are stored in Italian (they are keys of the database and of the API); this module
gives their English display name, and is what a search uses to match both.
"""

from __future__ import annotations

import unicodedata

from analytics.categorie import CATEGORIE
from analytics.spese import NON_CATEGORIZZATO
from core import settings
from core.i18n import REFERENCE, available_languages, t


def current_language() -> str:
    """The language in use: `APP_LANGUAGE` when it names a catalog, else English."""
    try:
        value = settings.get("APP_LANGUAGE")
    except ValueError:
        return REFERENCE
    base = str(value or "").strip().lower().split("-")[0]
    return base if base in available_languages() else REFERENCE


def current_timezone() -> str:
    """The time zone of the application (`APP_TIMEZONE`), UTC when it is not valid."""
    try:
        return str(settings.get("APP_TIMEZONE") or "UTC")
    except ValueError:
        return "UTC"


def text(key: str, **params) -> str:
    """The API's text `key` in the language in use."""
    return t(key, current_language(), **params)


class UserError(ValueError):
    """A request that cannot be answered, with a message already written for the person (built
    with `text`). Any other `ValueError` is a detail of the code and does not leave the API."""


def category_slug(stored: str) -> str:
    """`Spesa alimentare` -> `spesa_alimentare`: the catalog key of a stored category name.
    The web builds the same key (web/lib/categorie.ts), a test keeps the two in step."""
    folded = unicodedata.normalize("NFKD", stored).encode("ascii", "ignore").decode("ascii")
    return "_".join("".join(c if c.isalnum() else " " for c in folded.lower()).split())


def category_name(stored: str, lang: str | None = None) -> str:
    """Display name of a stored category in `lang`; a name the catalog does not know stays as
    stored."""
    key = f"cat.{category_slug(stored)}"
    name = t(key, lang or current_language())
    return stored if name == key else name


def category_names(stored: str) -> tuple[str, ...]:
    """Every name a search may match for a stored category: the stored (Italian) one and the
    English one."""
    return tuple(dict.fromkeys((stored, category_name(stored, "it"), category_name(stored, "en"))))


def stored_category(name: str) -> str:
    """The stored name of a category written in any of its names, whatever the capitals
    (`groceries` -> `Spesa alimentare`); a name that is no category stays as it is."""
    wanted = name.strip().casefold()
    for stored in (*CATEGORIE, NON_CATEGORIZZATO):
        if wanted in (n.casefold() for n in category_names(stored)):
            return stored
    return name


def portfolio_label() -> str:
    """Legend label of the portfolio series of the benchmark chart."""
    return text("benchmark.portfolio")
