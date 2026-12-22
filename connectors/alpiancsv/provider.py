"""Alpian: manual source, statements uploaded as CSV (phone upload or inbox folder)."""

from core.providers import Provider
from core.settings import Setting

PROVIDER = Provider(
    id="alpiancsv",
    name_key="alpiancsv.name",
    kind="manual",
    ingest_module="connectors.alpiancsv.run",
    ingest_order=40,
    settings=(
        Setting("ALPIAN_UPLOAD_TOKEN", "str", None, secret=True, group="provider:alpiancsv",
                required=False),
    ),
    data_sources=("alpiancsv",),
)
