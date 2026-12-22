"""Interactive Brokers through the Flex Web Service (automatic, nightly)."""

import re
from pathlib import Path

from core.i18n import register_catalog_dir
from core.providers import Fix, Provider
from core.settings import Setting

# Texts live next to the provider; importing it is enough to have them (a test or a
# script that imports only this module would otherwise get bare keys back).
register_catalog_dir(Path(__file__).resolve().parent / "locales")

GROUP = "provider:ibkr"

# Flex Web Service error codes the owner can fix by hand -> the fix's i18n key stem
# (texts in connectors/ibkr/locales: `<stem>.title` and `<stem>.steps`).
_FIXES = (
    (re.compile(r"\b1012\b"), "ibkr.fix.token_expired"),
    (re.compile(r"\b1015\b"), "ibkr.fix.token_invalid"),
    (re.compile(r"\b1014\b"), "ibkr.fix.query_invalid"),
)


def diagnose(error: str) -> Fix | None:
    """The known remedy for a Flex error text (`[1012] Token has expired`, …), else `None`."""
    for pattern, stem in _FIXES:
        if pattern.search(error):
            return Fix(f"{stem}.title", f"{stem}.steps", {})
    return None


PROVIDER = Provider(
    id="ibkr",
    name_key="ibkr.name",
    kind="automatic",
    ingest_module="connectors.ibkr.run",
    ingest_order=20,
    settings=(
        Setting("IBKR_FLEX_TOKEN", "str", None, secret=True, group=GROUP),
        Setting("IBKR_FLEX_QUERY_ID", "str", None, group=GROUP),
    ),
    freshness_days=4,
    data_sources=("ibkr",),
    diagnose=diagnose,
    setup_help_key="ibkr.setup_help",
)
