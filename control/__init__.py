"""The control service: the only writer of the settings page's files.

`python -m control` serves a small JSON API on the Compose network (no published port). The web
app forwards the browser's requests to it. It holds the login and the settings file, so it is
the part of the application that guards the keys to the user's bank accounts.

Registers its own text catalog on import."""

from pathlib import Path

from core import settings
from core.i18n import REFERENCE, register_catalog_dir

register_catalog_dir(Path(__file__).resolve().parent / "locales")


def language() -> str:
    """`APP_LANGUAGE`, or English when its value is wrong: a bad language must not take down the
    page that can correct it."""
    try:
        return settings.get("APP_LANGUAGE") or REFERENCE
    except ValueError:
        return REFERENCE
