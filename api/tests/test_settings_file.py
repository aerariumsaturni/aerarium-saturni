"""The API reads the values saved from the settings page (`config/api/settings.json`)."""

from __future__ import annotations

import os

from fastapi.testclient import TestClient

from api.main import app
from core import overrides


def test_a_value_saved_between_two_requests_is_seen_by_the_second(settings_folder, monkeypatch):
    monkeypatch.setenv("DISPLAY_CCY_DEFAULT", "CHF")
    monkeypatch.delenv("ALPIAN_UPLOAD_TOKEN", raising=False)
    # the API container mounts only the api/ subfolder, as /app/config
    monkeypatch.setattr(overrides, "CONFIG_DIR", settings_folder / "api")
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert os.environ["DISPLAY_CCY_DEFAULT"] == "CHF"
        overrides.save({"DISPLAY_CCY_DEFAULT": "USD", "ALPIAN_UPLOAD_TOKEN": "tok-123"},
                       folder=settings_folder)
        client.get("/health")
        assert os.environ["DISPLAY_CCY_DEFAULT"] == "USD"
        assert os.environ["ALPIAN_UPLOAD_TOKEN"] == "tok-123"
        overrides.save({}, reset=["ALPIAN_UPLOAD_TOKEN"], folder=settings_folder)
        client.get("/health")
        assert "ALPIAN_UPLOAD_TOKEN" not in os.environ


def test_an_install_without_the_folder_serves_as_before(settings_folder):
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200


def test_the_api_says_whether_the_dashboard_asks_for_a_login(settings_folder, monkeypatch):
    monkeypatch.setenv("DASHBOARD_LOGIN_REQUIRED", "")      # undone at the end, whatever apply() does
    monkeypatch.delenv("DASHBOARD_LOGIN_REQUIRED")
    monkeypatch.setattr(overrides, "CONFIG_DIR", settings_folder / "api")
    with TestClient(app) as client:
        assert client.get("/api/access").json() == {"login_required": False}    # off by default
        overrides.save({"DASHBOARD_LOGIN_REQUIRED": "true"}, folder=settings_folder)
        assert client.get("/api/access").json() == {"login_required": True}
        monkeypatch.setenv("DASHBOARD_LOGIN_REQUIRED", "maybe")               # unreadable: closed
        monkeypatch.setattr(overrides, "apply", lambda *a, **k: None)
        assert client.get("/api/access").json() == {"login_required": True}
