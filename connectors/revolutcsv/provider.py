"""Revolut history from a CSV statement: a one-off backfill tool, not part of the nightly run."""

from core.providers import Provider

PROVIDER = Provider(
    id="revolutcsv",
    name_key="revolutcsv.name",
    kind="manual",
    ingest_module=None,
    cli_modules=("run", "gapfill"),
)
