"""Provider contract: what a data source tells the rest of the system about itself.

Each connector package `connectors/<id>/` exposes `PROVIDER = Provider(...)` in its
`provider.py`. The registry discovers them, registers their settings and their
`locales/` catalogs, and derives two settings per provider:
`PROVIDER_<ID>_ENABLED` and, when the provider has a freshness threshold,
`PROVIDER_<ID>_FRESHNESS_DAYS`. Adding a provider never touches core files.

See docs/en/providers/writing-a-provider.md.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal

from core import i18n, settings
from core.settings import Setting


@dataclass(frozen=True)
class Fix:
    """A known remedy: i18n keys for its title and steps, plus their parameters."""
    title_key: str
    steps_key: str
    params: dict[str, str]


@dataclass(frozen=True)
class Incident:
    """Something broken right now; texts are already translated and redacted."""
    key: str
    title: str
    detail: str
    fix_steps: str
    alert_type: str = "source_broken"


def owns_key(provider_id: str, key: str) -> bool:
    """Whether an incident key belongs to a provider's `extra_checks`: `<prefix>:<provider_id>:<subject>`.
    The monitor keeps such incidents open while that provider's checks crash. `<prefix>:<provider_id>`
    without a subject is a core check's key (`ingest:`, `stale:`, `upload-rejected:`)."""
    parts = key.split(":", 2)
    return len(parts) == 3 and parts[1] == provider_id and bool(parts[2])


@dataclass(frozen=True)
class CheckContext:
    conn: Any
    now: datetime
    lang: str


def _no_fix(error: str) -> Fix | None:
    return None


def _no_checks(ctx: CheckContext) -> list[Incident]:
    return []


def _never() -> bool:
    return False


@dataclass(frozen=True)
class Provider:
    id: str
    name_key: str
    kind: Literal["automatic", "manual"]
    ingest_module: str | None
    ingest_order: int = 100
    settings: tuple[Setting, ...] = ()
    default_enabled: bool = False
    freshness_days: int | None = None
    data_sources: tuple[str, ...] = ()
    diagnose: Callable[[str], Fix | None] = _no_fix
    extra_checks: Callable[[CheckContext], list[Incident]] = _no_checks
    cli_modules: tuple[str, ...] = ()
    # i18n key of the steps that get the values this provider needs, shown on the settings page
    # while some are missing. Empty: the page asks for the fields without further help.
    setup_help_key: str = ""
    # i18n key of what the user must know before turning the provider on, such as terms of the
    # source that may forbid automated use. The settings page shows it while the provider is off.
    terms_key: str = ""
    # True when the user switched off everything this provider would update (every bank, say)
    # while the provider itself is on: no new data is then expected, and none is an alert.
    idle: Callable[[], bool] = _never

    @property
    def enabled_setting(self) -> str:
        return f"PROVIDER_{self.id.upper()}_ENABLED"

    @property
    def freshness_setting(self) -> str:
        return f"PROVIDER_{self.id.upper()}_FRESHNESS_DAYS"


_REGISTRY: dict[str, Provider] | None = None


def _register(provider: Provider) -> None:
    group = f"provider:{provider.id}"
    settings.register(*provider.settings)
    settings.register(Setting(provider.enabled_setting, "bool",
                              "true" if provider.default_enabled else "false", group=group))
    if provider.freshness_days is not None:
        settings.register(Setting(provider.freshness_setting, "int",
                                  str(provider.freshness_days), group=group, minimum=1))


def discover(package_dir: Path, package: str) -> dict[str, Provider]:
    """Import every `<package_dir>/*/provider.py`; duplicate ids → `ValueError`.

    Nothing is registered unless every descriptor is valid."""
    found: dict[str, tuple[Provider, Path]] = {}
    for descriptor in sorted(Path(package_dir).glob("*/provider.py")):
        module = importlib.import_module(f"{package}.{descriptor.parent.name}.provider")
        provider: Provider = module.PROVIDER
        if provider.id in found:
            raise ValueError(f"provider id {provider.id!r} declared twice "
                             f"({found[provider.id][1].name} and {descriptor.parent.name})")
        found[provider.id] = (provider, descriptor.parent)
    for provider, folder in found.values():
        if (folder / "locales").is_dir():
            i18n.register_catalog_dir(folder / "locales")
        _register(provider)
    return {pid: provider for pid, (provider, _) in found.items()}


def registry() -> dict[str, Provider]:
    """Every provider shipped in `connectors/`, by id (discovered once per process)."""
    global _REGISTRY
    if _REGISTRY is None:
        import connectors
        _REGISTRY = discover(Path(connectors.__file__).resolve().parent, "connectors")
    return _REGISTRY


def enabled() -> list[Provider]:
    """Providers switched on in settings, by `ingest_order` then id."""
    on = [p for p in registry().values() if settings.get(p.enabled_setting)]
    return sorted(on, key=lambda p: (p.ingest_order, p.id))


def get_provider(provider_id: str) -> Provider:
    try:
        return registry()[provider_id]
    except KeyError:
        raise KeyError(f"unknown provider {provider_id!r}") from None


def effective_freshness_days(provider: Provider) -> int | None:
    """Freshness threshold in days, `PROVIDER_<ID>_FRESHNESS_DAYS` overriding the default."""
    if provider.freshness_days is None:
        return None
    registry()  # makes sure the derived setting is registered
    return settings.get(provider.freshness_setting)


# Ingest steps that are not providers. Keep in sync with PIPELINE_STEPS in jobs/run_ingestion.py
# (the jobs image is not part of the report image, hence the copy; a monitor test compares them).
PIPELINE_STEPS = ("paypal", "categorie")


def rerun_command(provider_id: str) -> str:
    """The command that runs only `provider_id` through the ingestion job
    (`INGESTION_SKIP` lists every other step). One line, no shell-specific quoting."""
    steps = {p.id for p in registry().values() if p.ingest_module} | set(PIPELINE_STEPS)
    others = ",".join(sorted(steps - {provider_id}))
    return f"docker compose run --rm -e INGESTION_SKIP={others} ingestion"
