"""Benchmark index levels (MSCI end-of-day data) for the portfolio comparison."""

from core.providers import Provider

PROVIDER = Provider(
    id="benchmark",
    name_key="benchmark.name",
    kind="automatic",
    ingest_module="connectors.benchmark.run",
    ingest_order=70,
    freshness_days=5,
    terms_key="benchmark.terms",
)
