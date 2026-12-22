"""Fixture comuni ai test dell'API.

The route tests are written on the EUR contract (amounts in euro, fixtures without
`fx_rates`): they set the display currency explicitly, so they keep validating
exactly what they validated whatever the default is. The default itself is proved in
`analytics/tests/test_valuta.py`.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _default_eur_per_i_test_storici(monkeypatch):
    monkeypatch.setenv("DISPLAY_CCY_DEFAULT", "EUR")
    monkeypatch.delenv("DISPLAY_CCY_ALLOWED", raising=False)


@pytest.fixture(autouse=True)
def _account_holder_names(monkeypatch):
    monkeypatch.setenv("TOPUP_OWNER_NAMES", "JANE EXAMPLE,EXAMPLE JANE")
    # An invented date, the one these tests expect; empty and other values have tests of their own.
    monkeypatch.setenv("COPERTURA_BANCARIA_PIENA_DA", "2022-05-01")


@pytest.fixture(autouse=True)
def _italian_notes_for_the_historic_tests(monkeypatch):
    """The notes these tests read were written in Italian; the language tests (test_language.py)
    set APP_LANGUAGE themselves."""
    monkeypatch.setenv("APP_LANGUAGE", "it")
