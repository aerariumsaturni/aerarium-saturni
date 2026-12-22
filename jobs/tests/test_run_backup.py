"""The backup wrapper applies the settings file, then hands over to `jobs/backup.sh`."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

from core import overrides

MODULE = Path(__file__).resolve().parent.parent / "run_backup.py"


@pytest.fixture
def wrapper():
    spec = importlib.util.spec_from_file_location("run_backup", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_it_applies_the_page_values_then_runs_the_script(wrapper, settings_folder, monkeypatch):
    monkeypatch.setenv("BACKUP_RETENTION_DAYS", "14")
    overrides.save({"BACKUP_RETENTION_DAYS": "30", "BACKUP_GPG_RECIPIENT": None})
    monkeypatch.setenv("BACKUP_GPG_RECIPIENT", "me@example.com")
    seen = {}

    def fake_exec(file, argv):
        seen.update(file=file, argv=argv, retention=os.environ["BACKUP_RETENTION_DAYS"],
                    recipient=os.environ["BACKUP_GPG_RECIPIENT"])

    monkeypatch.setattr(os, "execvp", fake_exec)
    wrapper.main()
    assert seen == {"file": "bash", "argv": ["bash", "jobs/backup.sh"],
                    "retention": "30", "recipient": ""}


def test_it_still_runs_the_script_without_a_settings_folder(wrapper, settings_folder, monkeypatch):
    calls = []
    monkeypatch.setattr(os, "execvp", lambda file, argv: calls.append(argv))
    wrapper.main()
    assert calls == [["bash", "jobs/backup.sh"]]


def test_a_broken_overlay_never_stops_the_backup(wrapper, settings_folder, monkeypatch):
    def boom(folder=None):
        raise RuntimeError("bug")

    monkeypatch.setattr(overrides, "apply", boom)
    calls = []
    monkeypatch.setattr(os, "execvp", lambda file, argv: calls.append(argv))
    wrapper.main()
    assert calls == [["bash", "jobs/backup.sh"]]
