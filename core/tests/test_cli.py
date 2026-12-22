"""`docker compose run --rm cli <provider> <module> [args…]`: allow-listed dispatch."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
import yaml

from core import cli, providers

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def fake_module(monkeypatch):
    """`connectors.enablebanking.consenso` replaced by a recorder."""
    seen = {}
    module = types.ModuleType("connectors.enablebanking.consenso")

    def main(argv=None):
        seen["argv"] = list(argv)
        return 3

    module.main = main
    monkeypatch.setitem(sys.modules, "connectors.enablebanking.consenso", module)
    return seen


def test_cli_dispatches_allowed_module_only(fake_module, capsys):
    assert cli.main(["enablebanking", "consenso", "stato", "--x"]) == 3
    assert fake_module["argv"] == ["stato", "--x"]

    for argv in (["nosuchprovider", "consenso"], ["enablebanking", "normalize"],
                 ["ibkr", "run"], ["enablebanking"], []):
        assert cli.main(argv) == 2, argv
        err = capsys.readouterr().err
        assert "enablebanking consenso" in err and "enablebanking link" in err


def test_cli_does_not_import_a_module_it_refuses(monkeypatch):
    monkeypatch.delitem(sys.modules, "connectors.enablebanking.normalize", raising=False)
    cli.main(["enablebanking", "normalize"])
    assert "connectors.enablebanking.normalize" not in sys.modules


def test_cli_module_without_argv_parameter_reads_sys_argv(monkeypatch):
    seen = {}
    module = types.ModuleType("connectors.enablebanking.link")
    module.main = lambda: seen.setdefault("argv", list(sys.argv)) and 0
    monkeypatch.setitem(sys.modules, "connectors.enablebanking.link", module)
    assert cli.main(["enablebanking", "link", "fetch"]) == 0
    assert seen["argv"][1:] == ["fetch"]


def test_cli_turns_system_exit_into_a_return_code(monkeypatch):
    module = types.ModuleType("connectors.enablebanking.consenso")

    def main(argv=None):
        raise SystemExit(2)

    module.main = main
    monkeypatch.setitem(sys.modules, "connectors.enablebanking.consenso", module)
    assert cli.main(["enablebanking", "consenso"]) == 2


def test_enablebanking_declares_its_cli_modules():
    assert providers.get_provider("enablebanking").cli_modules == ("consenso", "link")
    assert providers.get_provider("ibkr").cli_modules == ()


def test_history_importers_declare_their_cli_modules():
    assert providers.get_provider("revolutcsv").cli_modules == ("run", "gapfill")
    assert providers.get_provider("buddybankpdf").cli_modules == ("run",)


def test_compose_cli_service_shape():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    cli_service = compose["services"]["cli"]
    assert cli_service["profiles"] == ["tools"]
    assert cli_service["build"]["dockerfile"] == "worker/Dockerfile"
    assert cli_service["entrypoint"] == ["python", "-m", "core.cli"]
    assert cli_service["env_file"] in (".env", [".env"])
    assert "./secrets:/app/secrets" in cli_service["volumes"]
    assert "./connectors:/app/connectors:ro" in cli_service["volumes"]
    assert "ports" not in cli_service
    assert cli_service.get("restart", "no") == "no"


def test_api_service_receives_every_setting_the_api_reads():
    """A registered setting that api/ or analytics/ reads must reach the api container."""
    import re

    from core import settings

    registered = {s.key for s in settings.all_settings()}
    read = set()
    for folder in ("api", "analytics"):
        for path in (ROOT / folder).rglob("*.py"):  # subpackages too, tests excluded
            if "tests" in path.parts or "__pycache__" in path.parts:
                continue
            read |= set(re.findall(
                r"settings\.get\(\s*[\"']([A-Z][A-Z0-9_]*)[\"']", path.read_text(encoding="utf-8")
            ))
    read &= registered
    assert "TOPUP_OWNER_NAMES" in read  # guards the scan itself against going blind
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    env_keys = set(compose["services"]["api"]["environment"])
    assert not read - env_keys, f"missing from the api service environment: {sorted(read - env_keys)}"


def test_cli_applies_the_settings_file_before_any_command(monkeypatch, settings_folder):
    import os

    from core import overrides

    seen = {}
    monkeypatch.setitem(cli.BUILTINS, "migrate", lambda args: seen.setdefault(
        "name", os.environ.get("APP_NAME")) and 0)
    monkeypatch.setenv("APP_NAME", "From env")
    overrides.save({"APP_NAME": "From page"})
    cli.main(["migrate"])
    assert seen["name"] == "From page"
