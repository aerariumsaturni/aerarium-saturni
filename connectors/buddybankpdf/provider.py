"""Buddybank history from a PDF statement: a one-off backfill tool, not part of the nightly run."""

from core.providers import Provider

PROVIDER = Provider(
    id="buddybankpdf",
    name_key="buddybankpdf.name",
    kind="manual",
    ingest_module=None,
    cli_modules=("run",),
)
