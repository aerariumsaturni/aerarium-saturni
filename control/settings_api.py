"""The registered settings as the page shows them, and the changes it may make.

A secret leaves this module only as `masked` (its last 2 characters). Error texts name the rule,
never the value: they come from the catalogs, not from the exception that refused it.
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Callable

from control import language, rules
from core import overrides, providers, settings
from core.i18n import t
from core.settings import Setting

log = logging.getLogger("control")

# Rules checked by a validator (`core.settings.set_validator`), by key; the others follow the type.
_RULES = {"APP_LANGUAGE": "language", "APP_TIMEZONE": "timezone", "INGESTION_SKIP": "steps",
          "DISPLAY_CCY_DEFAULT": "currency", "DISPLAY_CCY_ALLOWED": "currencies",
          "COPERTURA_BANCARIA_PIENA_DA": "date", "AI_LLM_PROVIDER": "ai_provider",
          "PAYPAL_TOLLERANZA_CAMBIO": "ratio"}
# Registered, but no code reads it: the page does not offer what would change nothing.
_NOT_LISTED: set[str] = set()


# One change at a time: a rule between settings is checked on values nobody is changing.
_changing = threading.Lock()


class InvalidRequest(Exception):
    """The body does not have the agreed shape."""


class InvalidSettings(Exception):
    def __init__(self, fields: dict[str, str]):
        super().__init__("invalid settings")
        self.fields = fields


class SaveFailed(Exception):
    def __init__(self, code: str, status: int):
        super().__init__(code)
        self.code, self.status = code, status


# ---------------------------------------------------------------------------------- reading

def _text(key: str, fallback: str, lang: str, **params: str) -> str:
    text = t(key, lang, **params)
    return fallback if text == key else text


def label_and_help(setting: Setting, lang: str) -> tuple[str, str]:
    """`setting.<KEY>.label` and `.help`, from any catalog: a provider keeps its own next to its
    code. The two settings the registry derives for every provider have shared texts."""
    stem, params = f"setting.{setting.key}", {}
    for provider in providers.registry().values():
        if setting.key in (provider.enabled_setting, provider.freshness_setting):
            params = {"provider": t(provider.name_key, lang)}
            if t(f"{stem}.label", lang) == f"{stem}.label":
                stem = ("setting.provider_enabled" if setting.key == provider.enabled_setting
                        else "setting.provider_freshness")
    return (_text(setting.label_key or f"{stem}.label", setting.key, lang, **params),
            _text(setting.help_key or f"{stem}.help", "", lang, **params))


def _effective(setting: Setting) -> str:
    """The text in effect."""
    return _read(setting, os.environ.get(setting.key))


def _read(setting: Setting, raw: str | None) -> str:
    """What `raw` means: empty counts only where it is a choice (a schedule switched off)."""
    if raw is not None and (raw.strip() or setting.allow_empty):
        return raw.strip()
    return setting.default or ""


def _rule_text(setting: Setting, value: str, lang: str) -> str | None:
    """Why `value` is refused, or None. Never contains the value."""
    try:
        settings.validate(setting.key, value)
        return None
    except Exception:  # noqa: BLE001 - whatever the check raises, the value is not usable
        pass
    if any(ch in value for ch in "\0\r\n"):
        rule = "single_line"
    elif len(value.encode("utf-8", "surrogatepass")) > setting.max_length:
        rule = "too_long"
    elif not value.strip():
        rule = "empty"
    elif setting.key in _RULES:
        rule = _RULES[setting.key]
    elif setting.key.startswith("SCHEDULE_"):
        rule = "schedule"
    elif setting.type == "int":
        rule = "int_min" if setting.maximum is None else "int_range"
    elif setting.type in ("bool", "url", "email", "list"):
        rule = setting.type
    else:
        rule = "other"
    return t(f"control.invalid.{rule}", lang, minimum=setting.minimum, maximum=setting.maximum,
             limit=setting.max_length)


def _error(setting: Setting, value: str, source: str, stored: dict[str, str | None],
           lang: str) -> str | None:
    saved = stored.get(setting.key)
    if saved is not None and not setting.env_only:
        problem = _rule_text(setting, saved, lang)
        if problem:      # `overrides.apply()` skipped it
            return t("control.invalid.saved", lang, problem=problem)
    if source != "default" and value:
        return _rule_text(setting, value, lang)
    return None


def list_settings(group: str | None = None) -> list[dict[str, Any]]:
    """Every registered setting, or those of one group."""
    overrides.load_registry()
    overrides.apply()
    lang = language()
    try:
        stored = overrides.load()
    except overrides.OverridesError:       # `/state` reports it; the list still works from .env
        stored = {}
    items = []
    for setting in settings.all_settings():
        if setting.key in _NOT_LISTED or group is not None and setting.group != group:
            continue
        value, source = _effective(setting), overrides.source(setting.key)
        label, help_text = label_and_help(setting, lang)
        item = {"key": setting.key, "group": setting.group, "type": setting.type, "label": label,
                "help": help_text, "set": bool(value), "secret": setting.secret, "source": source,
                "env_only": setting.env_only, "allow_empty": setting.allow_empty,
                # no standard value to fall back on: an emptied field may be removed
                "optional": not setting.default,
                "error": _error(setting, value, source, stored, lang)}
        if setting.secret:
            item["masked"] = settings.masked(setting.key)
        else:
            item["value"] = value
        items.append(item)
    return items


def file_unreadable() -> bool:
    try:
        overrides.load()
    except overrides.OverridesError:
        return True
    return False


# ---------------------------------------------------------------------------------- writing

def _shape(body: Any) -> tuple[dict[str, Any], list[str], list[str]]:
    if not isinstance(body, dict) or set(body) - {"set", "remove", "reset"}:
        raise InvalidRequest
    new, remove, reset = body.get("set", {}), body.get("remove", []), body.get("reset", [])
    if not isinstance(new, dict) or not all(
            isinstance(keys, list) and all(isinstance(k, str) for k in keys)
            for keys in (remove, reset)):
        raise InvalidRequest
    return new, remove, reset


def change_settings(body: Any, host: str, confirm: Callable[[], None]) -> None:
    """Apply `{set, remove, reset}`, all or nothing. `host` is where the user is; `confirm` is
    called last, just before the file is written, and raises if the session has ended."""
    new, remove, reset = _shape(body)
    with _changing:
        _change(new, remove, reset, host, confirm)


def _change(new: dict[str, Any], remove: list[str], reset: list[str], host: str,
            confirm: Callable[[], None]) -> None:
    overrides.load_registry()
    overrides.apply()
    lang = language()
    fields: dict[str, str] = {}
    seen: set[str] = set()
    for key in [*new, *dict.fromkeys(remove), *dict.fromkeys(reset)]:
        setting = settings.definition(key)
        if setting is None:
            problem = t("control.invalid.unknown", lang)
        elif setting.env_only:
            problem = t("control.invalid.env_only", lang)
        elif key in seen:
            problem = t("control.invalid.twice", lang)
        elif key in new and not isinstance(new[key], str):
            problem = t("control.invalid.not_text", lang)
        elif key in new:
            problem = _rule_text(setting, new[key], lang)
        else:
            problem = None
        seen.add(key)
        if problem:
            fields[key] = problem

    def after(key: str) -> str:
        setting = settings.definition(key)
        if key in new:
            return new[key].strip()
        if key in remove:
            return _read(setting, "")
        return _read(setting, overrides.without_page(key)) if key in reset else _effective(setting)

    if not fields:
        fields = rules.broken(seen, after, host, lang)
    if fields:
        raise InvalidSettings(fields)
    if not seen:
        return
    _save({**new, **{key: None for key in remove}}, reset, confirm)


def store(changes: Callable[[], tuple[dict[str, str | None], list[str]]],
          confirm: Callable[[], None]) -> None:
    """Save what `changes()` returns, `(new values, keys to reset)`. It is called while nobody
    else is changing a setting, so it may start from the values in force."""
    with _changing:
        overrides.load_registry()
        overrides.apply()
        _save(*changes(), confirm)


def _save(changes: dict[str, str | None], reset: list[str], confirm: Callable[[], None]) -> None:
    try:
        overrides.save(changes, reset, confirm=confirm)
    except overrides.ApiCopyError:
        overrides.apply()
        log.error("settings saved, but the copy for the API could not be written")
        raise SaveFailed("api_copy", 500) from None
    except overrides.OverridesError:
        if file_unreadable():
            raise SaveFailed("settings_unreadable", 409) from None
        log.error("the settings could not be saved")
        raise SaveFailed("cannot_save", 500) from None
    overrides.apply()
    log.info("settings changed: %s", ", ".join(sorted({*changes, *reset})))
