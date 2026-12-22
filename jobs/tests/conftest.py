"""The ingestion tests run as if the scheduler started them: they must never open a database
connection for the guard. The tests of the guard itself remove this variable."""

import pytest


@pytest.fixture(autouse=True)
def _lock_held_by_scheduler(monkeypatch):
    monkeypatch.setenv("AERARIUM_JOB_LOCK_HELD", "1")
