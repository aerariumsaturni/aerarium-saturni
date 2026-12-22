"""Shared fixtures: invented account-holder names and the coverage date for the transfer rules."""

import pytest


@pytest.fixture(autouse=True)
def _account_holder_names(monkeypatch):
    monkeypatch.setenv("TOPUP_OWNER_NAMES", "JANE EXAMPLE,EXAMPLE JANE")
    # An invented date, the one these tests expect; empty and other values have tests of their own.
    monkeypatch.setenv("COPERTURA_BANCARIA_PIENA_DA", "2022-05-01")
