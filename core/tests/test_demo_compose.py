"""The demo stack (`compose.demo.yml`) must stay unable to touch a real install: its own project
name, no volume of any kind, no env file, loopback ports, and only the mock API's one file."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _demo() -> dict:
    return yaml.safe_load((ROOT / "compose.demo.yml").read_text(encoding="utf-8"))


def test_demo_is_a_project_of_its_own_with_no_volume_and_no_env_file():
    demo = _demo()
    assert demo["name"] == "aerarium-demo"
    assert not demo.get("volumes"), "the demo has no named volume"
    assert set(demo["services"]) == {"demo-api", "web"}
    for name, service in demo["services"].items():
        assert "env_file" not in service, name
        assert "secrets" not in service and "config" not in " ".join(service.get("volumes", [])), name
    assert demo["services"]["demo-api"]["volumes"] == [
        "./web/tests/mock/api-mock.mjs:/mock/api-mock.mjs:ro"]


def test_demo_publishes_only_on_loopback():
    for service in _demo()["services"].values():
        for port in service.get("ports", []):
            assert port.startswith("127.0.0.1:"), port


def test_demo_mock_file_exists_and_listens_where_the_container_needs_it():
    mock = (ROOT / "web/tests/mock/api-mock.mjs").read_text(encoding="utf-8")
    assert "MOCK_HOST" in mock
