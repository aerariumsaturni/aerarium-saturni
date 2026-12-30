"""ECB euro reference exchange rates; runs first because other sources convert with them."""

from core.providers import Provider

PROVIDER = Provider(
    id="ecb",
    name_key="ecb.name",
    kind="automatic",
    ingest_module="connectors.ecb.run",
    ingest_order=10,
    default_enabled=True,  # currency conversion needs it
    freshness_days=7,  # Christmas and Easter: 5 days between two dates, 6 when the next run reads them
)
