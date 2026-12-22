"""The metrics API. Its own texts (notes, labels, errors) live in `api/locales/`."""

from pathlib import Path

from core.i18n import register_catalog_dir

register_catalog_dir(Path(__file__).resolve().parent / "locales")
