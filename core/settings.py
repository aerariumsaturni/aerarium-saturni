"""Settings registry: one place that knows every configuration key.

Core, each provider and each alert type register the settings they read; values
come from the environment (Compose loads `.env`). The registry is what the
settings GUI will render and what `.env.example` is checked against.

Secret values are never logged or rendered: use `masked()` for display and
`secret_values()` for redaction (`core.redact`).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable, Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SettingType = Literal["str", "int", "bool", "list", "path", "url", "email"]

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}
_MASK = "••••"


@dataclass(frozen=True)
class Setting:
    key: str
    type: SettingType
    default: str | None
    secret: bool = False
    group: str = "core"
    label_key: str = ""
    help_key: str = ""
    # Only read for a provider setting with no default: False = the provider works without it
    # (`doctor` warns instead of failing).
    required: bool = True
    # True: only `.env` sets it (paths, mounts, database access); the settings file ignores it.
    env_only: bool = False
    # True: an empty value is a real choice (a schedule left empty switches its job off).
    allow_empty: bool = False
    # Bounds of an `int` setting (inclusive). Negative numbers are refused unless `minimum` < 0.
    minimum: int = 0
    maximum: int | None = None
    # Longest value the settings file accepts, in bytes. Linux cannot start a process when one
    # environment string reaches 128 KB, and every job receives these values that way.
    max_length: int = 4096


_REGISTRY: dict[str, Setting] = {}
_VALIDATORS: dict[str, Callable[[Any], None]] = {}


def register(*settings: Setting) -> None:
    """Register settings; re-registering an identical definition is a no-op."""
    for s in settings:
        current = _REGISTRY.get(s.key)
        if current is not None and current != s:
            raise ValueError(f"setting {s.key} already registered with a different definition")
        _REGISTRY[s.key] = s


def set_validator(key: str, check: Callable[[Any], None]) -> None:
    """Attach a check run on every `get(key)`; it raises `ValueError` on a bad value."""
    _VALIDATORS[key] = check


def _raw(key: str) -> str | None:
    """Environment value, or the default; an empty value counts as unset."""
    setting = _REGISTRY[key]
    value = os.environ.get(key)
    if value is None or value.strip() == "":
        return setting.default
    return value.strip()


def _convert(setting: Setting, raw: str) -> Any:
    if setting.type == "int":
        # Plain digits only: int() also takes "1_4", "+5" and non-ASCII digits, which `find`,
        # `sleep` and the other tools that receive the value do not.
        low, high = setting.minimum, setting.maximum
        if not re.fullmatch(r"-?[0-9]+" if low < 0 else r"[0-9]+", raw):
            raise ValueError(f"{setting.key} must be a whole number written in plain digits")
        number = int(raw)
        if number < low or (high is not None and number > high):
            span = f"at least {low}" if high is None else f"from {low} to {high}"
            raise ValueError(f"{setting.key} must be {span}")
        return number
    if setting.type == "bool":
        lowered = raw.lower()
        if lowered in _TRUE:
            return True
        if lowered in _FALSE:
            return False
        raise ValueError(f"{setting.key} must be one of 1/0, true/false, yes/no, on/off")
    if setting.type == "list":
        return [item.strip() for item in raw.split(",") if item.strip()]
    if setting.type == "path":
        return Path(raw)
    return raw


def get(key: str) -> Any:
    """Typed value of a registered setting (unknown key → `KeyError`)."""
    if key not in _REGISTRY:
        raise KeyError(f"setting {key} is not registered")
    setting = _REGISTRY[key]
    raw = _raw(key)
    if raw is None:
        return [] if setting.type == "list" else None
    value = _convert(setting, raw)
    if key in _VALIDATORS:
        _VALIDATORS[key](value)
    return value


def definition(key: str) -> Setting | None:
    """The registered definition of `key`, or None."""
    return _REGISTRY.get(key)


_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+$")


def validate(key: str, raw: str) -> None:
    """Check a value as the settings file would store it; raises `ValueError`.

    Messages name the key and the rule. A few validators also quote a non-secret part (an
    unknown time zone, step names); none of a secret setting quotes the value. An unknown key is
    a `KeyError`. An empty value passes only for a setting with `allow_empty`; a list value that
    has text but no item (",") is refused."""
    if key not in _REGISTRY:
        raise KeyError(f"setting {key} is not registered")
    setting = _REGISTRY[key]
    if any(ch in raw for ch in "\0\r\n"):
        raise ValueError(f"{key} must be a single line")
    if len(raw.encode("utf-8", "surrogatepass")) > setting.max_length:
        raise ValueError(f"{key} is longer than {setting.max_length} bytes")
    text = raw.strip()
    if not text:
        if setting.allow_empty:
            return
        raise ValueError(f"{key} cannot be empty")
    value = _convert(setting, text)
    if setting.type == "list" and not value:
        raise ValueError(f"{key} must name at least one item")
    if setting.type == "url":
        parts = urlparse(text)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError(f"{key} must be an http or https address")
    elif setting.type == "email" and not _EMAIL.match(text):
        raise ValueError(f"{key} must be an email address")
    if key in _VALIDATORS:
        _VALIDATORS[key](value)


def masked(key: str) -> str:
    """Display form: secrets as `••••` plus their last 2 characters, others in clear."""
    if key not in _REGISTRY:
        raise KeyError(f"setting {key} is not registered")
    raw = _raw(key)
    if not raw:
        return ""
    if not _REGISTRY[key].secret:
        return raw
    return _MASK if len(raw) <= 4 else _MASK + raw[-2:]


def all_settings() -> list[Setting]:
    """Every registered setting, in registration order."""
    return list(_REGISTRY.values())


def secret_values() -> list[str]:
    """Current non-empty values of secret settings (for redaction, never for display)."""
    values = []
    for s in _REGISTRY.values():
        if s.secret:
            value = os.environ.get(s.key, "").strip()
            if value:
                values.append(value)
    return values


def _check_timezone(value: str) -> None:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"APP_TIMEZONE: unknown time zone {value!r} "
                         "(use an IANA name such as Europe/Rome or UTC)") from None


def _check_iso_date(key: str) -> Callable[[Any], None]:
    def check(value: str) -> None:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError(f"{key} takes a date written YYYY-MM-DD, or nothing")
        try:
            date.fromisoformat(value)
        except ValueError:
            raise ValueError(f"{key} is not a real date") from None
    return check


def _check_positive_timeout(value: int) -> None:
    if value < 1:
        raise ValueError("SCHEDULER_JOB_TIMEOUT_MINUTES must be at least 1")


def _check_cron(key: str) -> Callable[[str], None]:
    def check(value: str) -> None:
        try:
            from scheduler.cron import parse
        except ImportError:   # an image without the scheduler cannot check; the scheduler will
            return
        try:
            parse(value)
        except ValueError as exc:
            raise ValueError(f"{key}: {exc}") from None
    return check


def _check_currency(key: str) -> Callable[[Any], None]:
    def check(value: Any) -> None:
        for code in value if isinstance(value, list) else [value]:
            if not re.fullmatch(r"[A-Z]{3}", code):
                raise ValueError(f"{key} takes 3-letter upper-case currency codes (CHF, EUR)")
    return check


def _check_ratio(value: str) -> None:
    try:
        number = float(value)
    except ValueError:
        number = -1.0
    if not 0 <= number < 1:
        raise ValueError("PAYPAL_TOLLERANZA_CAMBIO must be a number from 0 up to, not including, 1")


def _check_ingestion_skip(value: list[str]) -> None:
    try:
        from jobs.run_ingestion import all_steps
        known = all_steps()
    except Exception:   # noqa: BLE001 - without the orchestrator the names are checked at run time
        return
    unknown = [name for name in value if name not in known]
    if unknown:
        raise ValueError(f"INGESTION_SKIP names unknown steps: {', '.join(unknown)} "
                         f"(known: {', '.join(known)})")


register(
    Setting("APP_NAME", "str", "Aerarium Saturni"),
    Setting("APP_LANGUAGE", "str", "en"),
    Setting("APP_TIMEZONE", "str", "UTC"),
    Setting("APP_BASE_URL", "url", None),
    Setting("MONITOR_INTERVAL_MINUTES", "int", "15", group="monitor", minimum=1),
    Setting("MONITOR_DISK_PATH", "path", "/data", group="monitor", env_only=True),
    Setting("MONITOR_DISK_ALERT_PERCENT", "int", "85", group="monitor", minimum=1, maximum=100),
    Setting("CONSENT_WARNING_DAYS", "int", "7", group="monitor"),
    Setting("SCHEDULE_INGEST", "str", "0 7 * * *", group="scheduler", allow_empty=True),
    Setting("SCHEDULE_BACKUP", "str", "30 7 * * *", group="scheduler", allow_empty=True),
    Setting("SCHEDULE_GATE_PAYPAL", "str", "45 7 * * *", group="scheduler", allow_empty=True),
    Setting("SCHEDULE_GATE_CASH", "str", "0 9 * * 1", group="scheduler", allow_empty=True),
    Setting("SCHEDULE_GATE_FX", "str", "15 9 * * 1", group="scheduler", allow_empty=True),
    Setting("SCHEDULE_REPORT", "str", "0 8 1 * *", group="scheduler", allow_empty=True),
    Setting("SCHEDULER_JOB_TIMEOUT_MINUTES", "int", "120", group="scheduler", minimum=1),
    Setting("TOPUP_OWNER_NAMES", "list", "", group="analytics"),
    # Empty = the bank history counts as fully covered from its first movement.
    Setting("COPERTURA_BANCARIA_PIENA_DA", "str", None, group="analytics", allow_empty=True,
            max_length=10),
    Setting("INGESTION_SKIP", "list", "", group="scheduler"),
    Setting("FONTI_CARTA_PAYPAL", "list", "", group="analytics"),
    # The matching of PayPal with the bank lines. The defaults are those of the code
    # (`analytics/paypal_abbinamento.py`).
    Setting("PAYPAL_TOLLERANZA_CAMBIO", "str", "0.05", group="analytics"),
    Setting("PAYPAL_FINESTRA_GIORNI", "int", "7", group="analytics", minimum=0, maximum=30),
    Setting("PAYPAL_MATURAZIONE_GIORNI", "int", "10", group="analytics", minimum=1, maximum=90),
    # Ask the settings password before showing the dashboard (off: only the settings page asks).
    Setting("DASHBOARD_LOGIN_REQUIRED", "bool", "false"),
    Setting("DISPLAY_CCY_DEFAULT", "str", "EUR", group="display"),
    Setting("DISPLAY_CCY_ALLOWED", "list", "EUR,CHF", group="display"),
    Setting("BACKUP_RETENTION_DAYS", "int", "14", group="backup", minimum=1),
    Setting("BACKUP_GPG_RECIPIENT", "str", None, group="backup"),
    # Set in `.env` only: database access, Compose, mounts and host paths.
    Setting("POSTGRES_USER", "str", "fintech", group="env", env_only=True),
    Setting("POSTGRES_PASSWORD", "str", None, secret=True, group="env", env_only=True),
    Setting("POSTGRES_DB", "str", "fintech", group="env", env_only=True),
    Setting("POSTGRES_HOST", "str", "localhost", group="env", env_only=True),
    Setting("POSTGRES_PORT", "int", "5432", group="env", env_only=True, minimum=1,
            maximum=65535),
    Setting("MB_ADMIN_EMAIL", "str", None, group="env", env_only=True),
    Setting("MB_ADMIN_PASSWORD", "str", None, secret=True, group="env", env_only=True),
    Setting("GOCARDLESS_SECRET_ID", "str", None, group="env", env_only=True),
    Setting("GOCARDLESS_SECRET_KEY", "str", None, secret=True, group="env", env_only=True),
    Setting("BACKUP_GPG_PUBKEY_FILE", "path", None, group="env", env_only=True),
    Setting("BACKUP_OFFSITE_DIR", "path", None, group="env", env_only=True),
    Setting("CLAUDE_CONFIG_DIR", "path", None, group="env", env_only=True),
    Setting("CHAT_BIND_HOST", "str", None, group="env", env_only=True),
    Setting("COMPOSE_FILE", "str", None, group="env", env_only=True),
    Setting("COMPOSE_PATH_SEPARATOR", "str", None, group="env", env_only=True),
)
for _key in ("SCHEDULE_INGEST", "SCHEDULE_BACKUP", "SCHEDULE_GATE_PAYPAL", "SCHEDULE_GATE_CASH",
             "SCHEDULE_GATE_FX", "SCHEDULE_REPORT"):
    set_validator(_key, _check_cron(_key))
set_validator("DISPLAY_CCY_DEFAULT", _check_currency("DISPLAY_CCY_DEFAULT"))
set_validator("DISPLAY_CCY_ALLOWED", _check_currency("DISPLAY_CCY_ALLOWED"))
set_validator("COPERTURA_BANCARIA_PIENA_DA", _check_iso_date("COPERTURA_BANCARIA_PIENA_DA"))
set_validator("INGESTION_SKIP", _check_ingestion_skip)
set_validator("PAYPAL_TOLLERANZA_CAMBIO", _check_ratio)
set_validator("APP_TIMEZONE", _check_timezone)
set_validator("SCHEDULER_JOB_TIMEOUT_MINUTES", _check_positive_timeout)
