"""The scheduler: runs the scheduled jobs from inside a Compose service.

Registers its own text catalog on import, so `t("scheduler.…")` works wherever the package
is imported."""

from pathlib import Path

from core.i18n import register_catalog_dir

register_catalog_dir(Path(__file__).resolve().parent / "locales")
