"""Shared fixtures."""

from __future__ import annotations

import pytest


@pytest.fixture
def settings_folder(tmp_path, monkeypatch):
    """An empty settings folder that `core.overrides` uses by default; whatever `apply()` laid
    over the environment is undone afterwards."""
    from core import overrides

    folder = tmp_path / "config"
    monkeypatch.setattr(overrides, "CONFIG_DIR", folder)
    overrides.reset_state()
    yield folder
    overrides.reset_state()
