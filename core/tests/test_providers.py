"""Provider contract: discovery of `connectors/*/provider.py`, enabled list, settings."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from core import i18n, providers, settings
from core.providers import Fix, Provider

ROOT = Path(__file__).resolve().parents[2]
FIRST_PROVIDERS = {"ibkr", "enablebanking", "alpiancsv", "ecb", "benchmark",
                   "revolutcsv", "buddybankpdf"}


@pytest.fixture
def all_disabled(monkeypatch):
    for p in providers.registry().values():
        monkeypatch.delenv(p.enabled_setting, raising=False)
    return monkeypatch


def test_registry_discovers_all_first_providers():
    reg = providers.registry()
    assert FIRST_PROVIDERS <= set(reg)
    for pid, p in reg.items():
        assert isinstance(p, Provider) and p.id == pid
        assert i18n.t(p.name_key, "en") != p.name_key, f"{pid}: name missing in en"
        assert i18n.t(p.name_key, "it") != p.name_key, f"{pid}: name missing in it"


def test_first_descriptors_values():
    reg = providers.registry()
    assert reg["ibkr"].kind == "automatic" and reg["ibkr"].freshness_days == 4
    assert reg["enablebanking"].freshness_days == 4
    assert reg["ecb"].freshness_days == 5 and reg["benchmark"].freshness_days == 5
    assert reg["alpiancsv"].kind == "manual" and reg["alpiancsv"].freshness_days is None
    for backfill in ("revolutcsv", "buddybankpdf"):
        assert reg[backfill].ingest_module is None and reg[backfill].freshness_days is None
    secrets = {s.key for p in reg.values() for s in p.settings if s.secret}
    assert {"IBKR_FLEX_TOKEN", "ALPIAN_UPLOAD_TOKEN"} <= secrets
    assert [p.id for p in reg.values() if p.default_enabled] == ["ecb"]


def test_duplicate_provider_id_raises(tmp_path, monkeypatch):
    pkg = tmp_path / "dupconnectors"
    for name in ("one", "two"):
        (pkg / name).mkdir(parents=True)
        (pkg / name / "__init__.py").write_text("", encoding="utf-8")
        (pkg / name / "provider.py").write_text(
            "from core.providers import Provider\n"
            "PROVIDER = Provider(id='same', name_key='same.name', kind='manual',"
            " ingest_module=None)\n", encoding="utf-8")
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(ValueError, match="same"):
        providers.discover(pkg, "dupconnectors")


def test_enabled_respects_env_and_order(all_disabled):
    assert [p.id for p in providers.enabled()] == ["ecb"]
    all_disabled.setenv("PROVIDER_BENCHMARK_ENABLED", "true")
    all_disabled.setenv("PROVIDER_IBKR_ENABLED", "yes")
    all_disabled.setenv("PROVIDER_ECB_ENABLED", "false")
    assert [p.id for p in providers.enabled()] == ["ibkr", "benchmark"]


def test_get_provider():
    assert providers.get_provider("ibkr").id == "ibkr"
    with pytest.raises(KeyError):
        providers.get_provider("no-such-provider")


def test_freshness_override(monkeypatch):
    ibkr = providers.get_provider("ibkr")
    monkeypatch.delenv("PROVIDER_IBKR_FRESHNESS_DAYS", raising=False)
    assert providers.effective_freshness_days(ibkr) == 4
    monkeypatch.setenv("PROVIDER_IBKR_FRESHNESS_DAYS", "6")
    assert providers.effective_freshness_days(ibkr) == 6
    assert providers.effective_freshness_days(providers.get_provider("alpiancsv")) is None


def test_default_diagnose_and_checks():
    p = Provider(id="x", name_key="x.name", kind="manual", ingest_module=None)
    assert p.diagnose("anything") is None
    assert p.extra_checks(None) == []
    assert Fix("a", "b", {"k": "v"}).params == {"k": "v"}


def _env_example_keys() -> set[str]:
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    return set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]*)=", text, flags=re.MULTILINE))


def test_provider_settings_registered_and_documented():
    reg = providers.registry()
    registered = {s.key for s in settings.all_settings()}
    documented = _env_example_keys()
    expected: set[str] = set()
    for p in reg.values():
        expected |= {s.key for s in p.settings} | {p.enabled_setting}
        if p.freshness_days is not None:
            expected.add(p.freshness_setting)
    assert expected <= registered
    assert not sorted(expected - documented), sorted(expected - documented)
    assert not [s.key for s in settings.all_settings() if s.secret and s.default]


def test_report_image_ships_provider_descriptors():
    # report.run and the monitor discover providers at runtime: the import scan of
    # report/tests/test_dockerfile_report.py cannot see that dependency
    for image in ("worker",):
        lines = (ROOT / image / "Dockerfile").read_text(encoding="utf-8").splitlines()
        copied = {line.split()[1] for line in lines if line.startswith("COPY ")}
        assert {"core", "connectors"} <= copied, image


# ------------------------------------------------- incident keys of a provider's extra checks

def test_owns_key_needs_the_provider_id_as_second_segment_and_a_subject():
    assert providers.owns_key("enablebanking", "consent:enablebanking:Invented Bank")
    assert providers.owns_key("enablebanking", "stale:enablebanking:Invented Bank:with:colons")
    assert not providers.owns_key("enablebanking", "consent:Invented Bank")
    assert not providers.owns_key("enablebanking", "consent:ibkr:Invented Bank")
    assert not providers.owns_key("ibkr", "consent:ibkr")  # `<prefix>:<provider>` is a core check's key
    assert not providers.owns_key("ibkr", "ibkr:consent:x")


def _incident_calls(source: str):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Incident":
            yield node


def _literal_prefix(node: ast.expr) -> str | None:
    """The text a string expression starts with, up to its first interpolation; `None` when it
    is not a string literal or an f-string."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        prefix = ""
        for part in node.values:
            if not (isinstance(part, ast.Constant) and isinstance(part.value, str)):
                break
            prefix += part.value
        return prefix
    return None


def test_extra_checks_only_emit_keys_naming_their_provider():
    """The monitor carries a crashed provider's open incidents over by key, so every key a
    provider's `extra_checks` emits must be `<prefix>:<provider_id>:<subject>`."""
    checked = 0
    for descriptor in sorted((ROOT / "connectors").glob("*/provider.py")):
        provider = providers.registry()[descriptor.parent.name]  # folder name = provider id
        for call in _incident_calls(descriptor.read_text(encoding="utf-8")):
            key = next((kw.value for kw in call.keywords if kw.arg == "key"),
                       call.args[0] if call.args else None)
            prefix = _literal_prefix(key) if key is not None else None
            assert prefix is not None and re.match(rf"^[a-z][a-z0-9-]*:{re.escape(provider.id)}:", prefix), (
                f"{descriptor.parent.name}/provider.py:{call.lineno}: an incident key must be "
                f"'<prefix>:{provider.id}:<subject>' (a literal or an f-string starting so), got "
                f"{ast.unparse(key) if key is not None else 'no key'}")
            checked += 1
    assert checked >= 2  # enablebanking's consent and stale incidents
