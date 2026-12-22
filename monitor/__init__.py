"""The monitor: health checks, incident state and alert messages.

Registers its own text catalog on import, so `t("monitor.…")` works wherever the package
is imported (the report image runs it; tests import it directly)."""

from pathlib import Path

from core.i18n import register_catalog_dir

register_catalog_dir(Path(__file__).resolve().parent / "locales")
