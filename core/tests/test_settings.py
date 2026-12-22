"""Settings registry: typed reads from the environment, masking, `.env.example` contract."""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

from core import settings
from core.settings import Setting
from core.tests.registrations import MODULES

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def scratch():
    """Register throwaway settings and remove them afterwards."""
    added: list[str] = []

    def _add(*items: Setting) -> None:
        settings.register(*items)
        added.extend(s.key for s in items)

    yield _add
    for key in added:
        settings._REGISTRY.pop(key, None)


def test_get_typed_and_default(scratch, monkeypatch):
    scratch(
        Setting("T_STR", "str", "hello"),
        Setting("T_INT", "int", "15"),
        Setting("T_LIST", "list", "a, b"),
        Setting("T_PATH", "path", "data/x"),
        Setting("T_NONE", "url", None),
    )
    for key in ("T_STR", "T_INT", "T_LIST", "T_PATH", "T_NONE"):
        monkeypatch.delenv(key, raising=False)
    assert settings.get("T_STR") == "hello"
    assert settings.get("T_INT") == 15
    assert settings.get("T_LIST") == ["a", "b"]
    assert settings.get("T_PATH") == Path("data/x")
    assert settings.get("T_NONE") is None

    monkeypatch.setenv("T_INT", "30")
    monkeypatch.setenv("T_LIST", "x,,y ")
    assert settings.get("T_INT") == 30
    assert settings.get("T_LIST") == ["x", "y"]
    # an empty value (as in `KEY=` in .env) means "not set": the default applies
    monkeypatch.setenv("T_STR", "")
    assert settings.get("T_STR") == "hello"


def test_core_defaults(monkeypatch):
    for key in ("APP_NAME", "APP_LANGUAGE", "APP_TIMEZONE", "MONITOR_INTERVAL_MINUTES",
                "MONITOR_DISK_PATH", "MONITOR_DISK_ALERT_PERCENT", "CONSENT_WARNING_DAYS",
                "APP_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    assert settings.get("APP_NAME") == "Aerarium Saturni"
    assert settings.get("APP_LANGUAGE") == "en"
    assert settings.get("APP_TIMEZONE") == "UTC"
    assert settings.get("MONITOR_INTERVAL_MINUTES") == 15
    assert settings.get("MONITOR_DISK_PATH") == Path("/data")
    assert settings.get("MONITOR_DISK_ALERT_PERCENT") == 85
    assert settings.get("CONSENT_WARNING_DAYS") == 7
    assert settings.get("APP_BASE_URL") is None


def test_bool_parsing(scratch, monkeypatch):
    scratch(Setting("T_BOOL", "bool", "false"))
    for raw in ("1", "true", "TRUE", "yes", "on", " On "):
        monkeypatch.setenv("T_BOOL", raw)
        assert settings.get("T_BOOL") is True, raw
    for raw in ("0", "false", "no", "off", "OFF"):
        monkeypatch.setenv("T_BOOL", raw)
        assert settings.get("T_BOOL") is False, raw
    monkeypatch.delenv("T_BOOL")
    assert settings.get("T_BOOL") is False
    monkeypatch.setenv("T_BOOL", "maybe")
    with pytest.raises(ValueError, match="T_BOOL"):
        settings.get("T_BOOL")


def test_invalid_int_names_the_key(scratch, monkeypatch):
    scratch(Setting("T_INT2", "int", "1"))
    monkeypatch.setenv("T_INT2", "ten")
    with pytest.raises(ValueError, match="T_INT2"):
        settings.get("T_INT2")


def test_invalid_timezone_rejected(monkeypatch):
    monkeypatch.setenv("APP_TIMEZONE", "Mars/Olympus")
    with pytest.raises(ValueError, match="APP_TIMEZONE"):
        settings.get("APP_TIMEZONE")
    monkeypatch.setenv("APP_TIMEZONE", "Europe/Rome")
    assert settings.get("APP_TIMEZONE") == "Europe/Rome"


def test_unknown_key_raises():
    with pytest.raises(KeyError):
        settings.get("NOT_A_REGISTERED_KEY")


def test_conflicting_register_raises(scratch):
    scratch(Setting("T_SAME", "int", "1"))
    settings.register(Setting("T_SAME", "int", "1"))  # identical: no-op
    with pytest.raises(ValueError, match="T_SAME"):
        settings.register(Setting("T_SAME", "int", "2"))


def test_masked_secret_and_plain(scratch, monkeypatch):
    scratch(Setting("T_SECRET", "str", None, secret=True), Setting("T_PLAIN", "str", None))
    monkeypatch.delenv("T_SECRET", raising=False)
    monkeypatch.delenv("T_PLAIN", raising=False)
    assert settings.masked("T_SECRET") == ""
    assert settings.masked("T_PLAIN") == ""
    monkeypatch.setenv("T_SECRET", "abcdef123456")
    monkeypatch.setenv("T_PLAIN", "visible")
    assert settings.masked("T_SECRET") == "••••56"
    assert settings.masked("T_PLAIN") == "visible"
    monkeypatch.setenv("T_SECRET", "abc")  # too short to show any of it
    assert settings.masked("T_SECRET") == "••••"


def test_secret_values_only_secrets(scratch, monkeypatch):
    scratch(Setting("T_SECRET_A", "str", None, secret=True),
            Setting("T_SECRET_B", "str", None, secret=True),
            Setting("T_PLAIN_A", "str", None))
    monkeypatch.setenv("T_SECRET_A", "s3cr3t-value-a")
    monkeypatch.delenv("T_SECRET_B", raising=False)
    monkeypatch.setenv("T_PLAIN_A", "not-a-secret")
    values = settings.secret_values()
    assert "s3cr3t-value-a" in values
    assert "not-a-secret" not in values
    assert "" not in values


def test_all_settings_lists_registered():
    keys = {s.key for s in settings.all_settings()}
    assert {"APP_NAME", "APP_LANGUAGE", "APP_TIMEZONE", "APP_BASE_URL"} <= keys


def _env_example_keys() -> set[str]:
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    # `KEY=` documents a key; `#KEY=` documents an optional one left commented out
    return set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]*)=", text, flags=re.MULTILINE))


def test_every_registered_key_is_in_env_example():
    for module in MODULES:
        importlib.import_module(module)
    documented = _env_example_keys()
    missing = sorted(s.key for s in settings.all_settings() if s.key not in documented)
    assert not missing, f"registered but not documented in .env.example: {missing}"


def test_no_secret_has_default():
    for module in MODULES:
        importlib.import_module(module)
    with_default = sorted(s.key for s in settings.all_settings() if s.secret and s.default)
    assert not with_default, f"secrets must not have a default: {with_default}"


# Keys of `.env.example` that the settings page does not handle: none. A key is registered, or
# registered as `.env` only.
PENDING_4B: frozenset[str] = frozenset()


def _registered_keys() -> set[str]:
    from core import providers

    for module in MODULES:
        importlib.import_module(module)
    providers.registry()
    return {s.key for s in settings.all_settings()}


def test_every_env_key_is_registered_or_env_only():
    unregistered = _env_example_keys() - _registered_keys()
    listed = PENDING_4B
    assert unregistered == set(listed), (
        f"not registered and not in PENDING_4B: {sorted(unregistered - listed)}; "
        f"listed but registered or gone: {sorted(listed - unregistered)}")


def test_env_only_settings_are_documented_and_never_empty_by_choice():
    _registered_keys()
    env_only = [s for s in settings.all_settings() if s.env_only]
    assert {"POSTGRES_PASSWORD", "BACKUP_OFFSITE_DIR", "COMPOSE_FILE"} <= {s.key for s in env_only}
    assert not [s.key for s in env_only if s.allow_empty]


def test_validate_checks_type_format_and_emptiness():
    _registered_keys()
    settings.validate("APP_NAME", "Anything")
    settings.validate("SCHEDULE_INGEST", "")                       # empty = job off
    for key, bad in (("APP_NAME", " "), ("SCHEDULER_JOB_TIMEOUT_MINUTES", "x"),
                     ("NOTIFY_WEBHOOK_URL", "hook"), ("NOTIFY_EMAIL_TO", "nobody")):
        with pytest.raises(ValueError):
            settings.validate(key, bad)
    with pytest.raises(KeyError):
        settings.validate("NOT_A_SETTING", "x")


def test_coverage_date_accepts_a_date_or_nothing():
    _registered_keys()
    settings.validate("COPERTURA_BANCARIA_PIENA_DA", "")
    settings.validate("COPERTURA_BANCARIA_PIENA_DA", "2024-01-31")
    for bad in ("2024-1-31", "2024-02-30", "31/01/2024", "soon"):
        with pytest.raises(ValueError):
            settings.validate("COPERTURA_BANCARIA_PIENA_DA", bad)
