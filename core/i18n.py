"""Translations: `t(key)` looks up JSON catalogs found in `locales/<lang>.json` files.

Every package with user-facing text (core, monitor, report, each provider) keeps
its catalogs in its own `locales/` folder and registers it with
`register_catalog_dir()`. Languages are discovered from the files present; adding
a language is adding files, never a code change.

`en` is the reference catalog. Lookup order: requested language → its base
language (`pt-BR` → `pt`) → `en` → the key itself, so a missing translation
never crashes. Each core catalog may carry a `_format` block with its date
pattern and month names.
"""

from __future__ import annotations

import json
import logging
import string
from datetime import date
from pathlib import Path

from core import settings

log = logging.getLogger(__name__)

REFERENCE = "en"
FORMAT_KEY = "_format"
CORE_LOCALES = Path(__file__).resolve().parent / "locales"

# catalog dir → language → entries (the `_format` block included)
_SOURCES: dict[Path, dict[str, dict]] = {}
_MERGED: dict[str, dict[str, str]] | None = None


class _KeepMissing(dict):
    def __missing__(self, name: str) -> str:
        return "{" + name + "}"


def register_catalog_dir(path: Path) -> None:
    """Load every `<path>/*.json` (file stem = language code); re-registering reloads."""
    global _MERGED
    path = Path(path).resolve()
    catalogs: dict[str, dict] = {}
    for f in sorted(path.glob("*.json")):
        with f.open(encoding="utf-8") as fh:
            catalogs[f.stem] = json.load(fh)
    _SOURCES[path] = catalogs
    _MERGED = None


def _merged() -> dict[str, dict[str, str]]:
    global _MERGED
    if _MERGED is None:
        merged: dict[str, dict[str, str]] = {}
        for catalogs in _SOURCES.values():
            for lang, entries in catalogs.items():
                merged.setdefault(lang, {}).update(
                    {k: v for k, v in entries.items() if k != FORMAT_KEY})
        _MERGED = merged
    return _MERGED


def _chain(lang: str) -> list[str]:
    chain = [lang]
    if "-" in lang:
        chain.append(lang.split("-")[0])
    if REFERENCE not in chain:
        chain.append(REFERENCE)
    return chain


def _language(lang: str | None) -> str:
    return lang or settings.get("APP_LANGUAGE")


def t(key: str, lang: str | None = None, **params) -> str:
    """Translated text for `key`, with `{param}` placeholders filled from `params`."""
    merged = _merged()
    text = key
    for candidate in _chain(_language(lang)):
        if key in merged.get(candidate, {}):
            text = merged[candidate][key]
            break
    try:
        return string.Formatter().vformat(text, (), _KeepMissing(params))
    except (ValueError, IndexError, AttributeError, KeyError):
        log.warning("i18n: cannot format %s", key)
        return text


def available_languages() -> list[str]:
    """Languages that have a core catalog: the valid values of `APP_LANGUAGE`."""
    return sorted(_SOURCES.get(CORE_LOCALES.resolve(), {}))


def _format_block(lang: str | None) -> dict:
    core = _SOURCES.get(CORE_LOCALES.resolve(), {})
    for candidate in _chain(_language(lang)):
        block = core.get(candidate, {}).get(FORMAT_KEY)
        if block:
            return block
    return {}


def format_date(d: date, lang: str | None = None) -> str:
    """`d` in the language's date pattern (e.g. `Dec 21, 2026` / `21/12/2026`)."""
    fmt = _format_block(lang)
    months = fmt.get("months", [str(m) for m in range(1, 13)])
    short = fmt.get("months_short", months)
    return fmt.get("date", "{y}-{mm}-{dd}").format(
        d=d.day, dd=f"{d.day:02d}", m=d.month, mm=f"{d.month:02d}", y=d.year,
        month=months[d.month - 1], mon=short[d.month - 1])


def format_month(yyyymm: str, lang: str | None = None) -> str:
    """`"2026-12"` as a month name and year (e.g. `December 2026` / `dicembre 2026`)."""
    year, month = (int(part) for part in yyyymm.split("-")[:2])
    fmt = _format_block(lang)
    months = fmt.get("months", [str(m) for m in range(1, 13)])
    return fmt.get("month", "{month} {y}").format(month=months[month - 1], y=year, m=month)


def _params(text: str) -> set[str]:
    try:
        return {name for _, name, _, _ in string.Formatter().parse(text) if name}
    except ValueError:
        return {"<unbalanced braces>"}


def catalog_problems(required: tuple[str, ...] = ("en", "it")) -> list[str]:
    """Problems that must fail the build: keys missing in a required language,
    keys `en` doesn't have, `{param}` mismatches, non-text values."""
    merged = _merged()
    reference = merged.get(REFERENCE, {})
    problems: list[str] = []
    for path, catalogs in sorted(_SOURCES.items()):
        where = f"{path.parent.name}/{path.name}"
        own_reference = {k for k in catalogs.get(REFERENCE, {}) if k != FORMAT_KEY}
        for lang in required:
            for key in sorted(own_reference - set(merged.get(lang, {}))):
                problems.append(f"{where}: {lang} is missing key {key}")
        for lang, entries in sorted(catalogs.items()):
            for key, text in sorted(entries.items()):
                if key == FORMAT_KEY:
                    continue
                if not isinstance(text, str):
                    problems.append(f"{where}/{lang}.json: {key} is not a string")
                elif key not in reference:
                    problems.append(f"{where}/{lang}.json: unknown key {key} (not in en)")
                elif _params(text) != _params(reference[key]):
                    problems.append(f"{where}/{lang}.json: {key} param mismatch "
                                    f"{sorted(_params(text))} vs en {sorted(_params(reference[key]))}")
    core = _SOURCES.get(CORE_LOCALES.resolve(), {})
    for lang in required:
        months = core.get(lang, {}).get(FORMAT_KEY, {}).get("months", [])
        if len(months) != 12:
            problems.append(f"core/locales/{lang}.json: _format.months must list 12 months")
    return problems


def coverage() -> dict[str, float]:
    """Per language, the share of `en` keys it translates (1.0 = complete)."""
    merged = _merged()
    reference = set(merged.get(REFERENCE, {}))
    if not reference:
        return {lang: 1.0 for lang in merged}
    return {lang: len(reference & set(entries)) / len(reference)
            for lang, entries in sorted(merged.items())}


def _check_language(value: str) -> None:
    languages = available_languages()
    if value not in languages:
        raise ValueError(f"APP_LANGUAGE: {value!r} has no catalog "
                         f"(available: {', '.join(languages)})")


register_catalog_dir(CORE_LOCALES)
settings.set_validator("APP_LANGUAGE", _check_language)
