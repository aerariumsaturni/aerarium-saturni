"""i18n: catalogs discovered from `locales/<lang>.json`, English fallback, parity checks."""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from core import i18n, settings


@pytest.fixture(autouse=True)
def isolated_catalogs(monkeypatch):
    """Each test may register temporary catalog dirs; restore the real ones afterwards."""
    monkeypatch.setattr(i18n, "_SOURCES", dict(i18n._SOURCES))
    monkeypatch.setattr(i18n, "_MERGED", None)
    monkeypatch.delenv("APP_LANGUAGE", raising=False)


def _catalog_dir(tmp_path: Path, name: str, catalogs: dict[str, dict]) -> Path:
    d = tmp_path / name
    d.mkdir()
    for lang, entries in catalogs.items():
        (d / f"{lang}.json").write_text(json.dumps(entries), encoding="utf-8")
    return d


def test_t_formats_params(tmp_path):
    i18n.register_catalog_dir(_catalog_dir(tmp_path, "pkg", {
        "en": {"pkg.hello": "Hello {name}, {count} new"},
        "it": {"pkg.hello": "Ciao {name}, {count} nuovi"},
    }))
    assert i18n.t("pkg.hello", "en", name="Ada", count=3) == "Hello Ada, 3 new"
    assert i18n.t("pkg.hello", "it", name="Ada", count=3) == "Ciao Ada, 3 nuovi"
    # a missing parameter stays visible instead of crashing
    assert i18n.t("pkg.hello", "en", name="Ada") == "Hello Ada, {count} new"


def test_t_uses_app_language_by_default(tmp_path, monkeypatch):
    i18n.register_catalog_dir(_catalog_dir(tmp_path, "pkg", {
        "en": {"pkg.k": "english"}, "it": {"pkg.k": "italiano"},
    }))
    assert i18n.t("pkg.k") == "english"
    monkeypatch.setenv("APP_LANGUAGE", "it")
    assert i18n.t("pkg.k") == "italiano"


def test_missing_key_falls_back_to_en(tmp_path):
    i18n.register_catalog_dir(_catalog_dir(tmp_path, "pkg", {
        "en": {"pkg.only_en": "only English"}, "it": {},
    }))
    assert i18n.t("pkg.only_en", "it") == "only English"
    assert i18n.t("pkg.only_en", "xx") == "only English"   # unknown language too


def test_regional_language_falls_back_to_base(tmp_path):
    i18n.register_catalog_dir(_catalog_dir(tmp_path, "pkg", {
        "en": {"pkg.k": "english"}, "pt": {"pkg.k": "português"},
    }))
    assert i18n.t("pkg.k", "pt-BR") == "português"


def test_unknown_key_returns_key():
    assert i18n.t("no.such.key", "en") == "no.such.key"


def test_catalog_parity():
    assert i18n.catalog_problems() == []


def test_catalog_parity_names_missing_key(tmp_path):
    i18n.register_catalog_dir(_catalog_dir(tmp_path, "newprovider", {
        "en": {"newprovider.name": "New provider"},
    }))
    problems = i18n.catalog_problems()
    assert any("newprovider.name" in p and "it" in p for p in problems), problems


def test_param_mismatch_fails(tmp_path):
    i18n.register_catalog_dir(_catalog_dir(tmp_path, "pkg", {
        "en": {"pkg.k": "{count} items"}, "it": {"pkg.k": "{numero} elementi"},
    }))
    problems = i18n.catalog_problems()
    assert any("pkg.k" in p and "param" in p for p in problems), problems


def test_format_month_en_it():
    assert i18n.format_month("2026-12", "en") == "December 2026"
    assert i18n.format_month("2026-12", "it") == "dicembre 2026"
    assert i18n.format_date(date(2026, 12, 21), "en") == "Dec 21, 2026"
    assert i18n.format_date(date(2026, 12, 21), "it") == "21/12/2026"
    assert i18n.format_date(date(2026, 3, 5), "it") == "05/03/2026"


def test_partial_language_falls_back_and_reports_coverage(tmp_path):
    i18n.register_catalog_dir(_catalog_dir(tmp_path, "partial", {
        "en": {"partial.one": "One", "partial.two": "Two"},
        "it": {"partial.one": "Uno", "partial.two": "Due"},
        "de": {"partial.one": "Eins"},
    }))
    assert i18n.t("partial.one", "de") == "Eins"
    assert i18n.t("partial.two", "de") == "Two"
    assert i18n.coverage()["de"] < 1
    assert i18n.coverage()["en"] == 1
    assert i18n.catalog_problems() == []
    # dates in a language without its own `_format` use the English one
    assert i18n.format_month("2026-12", "de") == "December 2026"


def test_unknown_key_in_translation_fails(tmp_path):
    i18n.register_catalog_dir(_catalog_dir(tmp_path, "pkg", {
        "en": {"pkg.k": "k"}, "it": {"pkg.k": "k", "pkg.typo": "refuso"},
    }))
    problems = i18n.catalog_problems()
    assert any("pkg.typo" in p for p in problems), problems


def test_new_language_needs_no_code_change(tmp_path, monkeypatch):
    core_copy = tmp_path / "core_locales"
    shutil.copytree(i18n.CORE_LOCALES, core_copy)
    (core_copy / "fr.json").write_text(json.dumps({"_format": {
        "date": "{dd}/{mm}/{y}", "month": "{month} {y}",
        "months": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
                   "août", "septembre", "octobre", "novembre", "décembre"]}}),
        encoding="utf-8")
    monkeypatch.setattr(i18n, "CORE_LOCALES", core_copy)
    i18n.register_catalog_dir(core_copy)
    assert "fr" in i18n.available_languages()
    assert i18n.format_month("2026-12", "fr") == "décembre 2026"
    monkeypatch.setenv("APP_LANGUAGE", "fr")
    assert settings.get("APP_LANGUAGE") == "fr"


def test_app_language_must_be_available(monkeypatch):
    assert {"en", "it"} <= set(i18n.available_languages())
    monkeypatch.setenv("APP_LANGUAGE", "it")
    assert settings.get("APP_LANGUAGE") == "it"
    monkeypatch.setenv("APP_LANGUAGE", "xx")
    with pytest.raises(ValueError, match="APP_LANGUAGE") as err:
        settings.get("APP_LANGUAGE")
    assert "en" in str(err.value) and "it" in str(err.value)
