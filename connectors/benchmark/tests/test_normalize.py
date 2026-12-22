"""Test di normalize(): JSON MSCI -> righe benchmark_prices.

L'endpoint NON è documentato: ogni cambio di forma o risposta vuota
deve far FALLIRE in modo rumoroso (MsciFormatError), mai scrivere righe
inventate o tacere.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from connectors.benchmark.normalize import (
    SOURCE_MSCI,
    MsciFormatError,
    normalize,
)
from connectors.benchmark.tests.conftest import make_msci_json


def test_normalize_levels_to_rows():
    body = make_msci_json([(20260924, 523.5), (20260925, 525.08)])
    data = normalize(body, symbol="MSCI_ACWI_NR_EUR")
    assert [r.date for r in data.rows] == [date(2026, 9, 24), date(2026, 9, 25)]
    assert data.rows[-1].close == Decimal("525.08")
    assert all(r.symbol == "MSCI_ACWI_NR_EUR" for r in data.rows)
    # livelli già in EUR: nessuna conversione BCE a valle
    assert all(r.currency == "EUR" for r in data.rows)
    assert all(r.source == SOURCE_MSCI == "msci" for r in data.rows)


def test_normalize_sorts_and_dedups_by_date():
    body = make_msci_json(
        [(20260925, 525.08), (20260924, 523.5), (20260925, 525.10)]
    )
    data = normalize(body, symbol="X")
    assert [r.date for r in data.rows] == [date(2026, 9, 24), date(2026, 9, 25)]
    assert data.rows[-1].close == Decimal("525.10")  # l'ultima vista vince


def test_normalize_ignores_extra_keys():
    body = make_msci_json([(20260925, 525.08)], index_code="892400")
    assert len(normalize(body, symbol="X").rows) == 1


def test_calc_date_as_string_is_accepted():
    body = '{"indexes": {"INDEX_LEVELS": [{"level_eod": 1.5, "calc_date": "20260925"}]}}'
    assert normalize(body, symbol="X").rows[0].date == date(2026, 9, 25)


@pytest.mark.parametrize(
    "body",
    [
        "non json <html>",
        "[]",
        "{}",
        '{"indexes": null}',
        '{"indexes": {}}',
        '{"indexes": {"INDEX_LEVELS": {}}}',
        '{"indexes": {"INDEX_LEVELS": [{"calc_date": 20260925}]}}',
        '{"indexes": {"INDEX_LEVELS": [{"level_eod": 1.0}]}}',
        '{"indexes": {"INDEX_LEVELS": [{"level_eod": "abc", "calc_date": 20260925}]}}',
        '{"indexes": {"INDEX_LEVELS": [{"level_eod": -3, "calc_date": 20260925}]}}',
        '{"indexes": {"INDEX_LEVELS": [{"level_eod": 1.0, "calc_date": 2026925}]}}',
        '{"indexes": {"INDEX_LEVELS": [{"level_eod": 1.0, "calc_date": 20261345}]}}',
        '{"indexes": {"INDEX_LEVELS": [1, 2]}}',
    ],
)
def test_shape_change_fails_loudly(body):
    """Qualunque deviazione dalla forma attesa è un errore, non un dato."""
    with pytest.raises(MsciFormatError):
        normalize(body, symbol="X")


def test_empty_levels_fail_loudly():
    """Una risposta ben formata ma VUOTA non è un successo."""
    with pytest.raises(MsciFormatError) as exc:
        normalize(make_msci_json([]), symbol="MSCI_USA_NR_EUR")
    assert "vuot" in str(exc.value).lower()


def test_msci_format_error_is_a_value_error():
    # run.py intercetta ValueError: il nuovo errore deve restarne sottoclasse
    assert issubclass(MsciFormatError, ValueError)


# --- identità della serie: la risposta deve essere QUELLA chiesta -------------

def test_identity_matches_request():
    body = make_msci_json([(20260925, 1.0)], code="984000")
    rows = normalize(body, symbol="MSCI_USA_NR_EUR", index_code="984000").rows
    assert len(rows) == 1


@pytest.mark.parametrize(
    "kw",
    [
        {"code": "990100"},     # indice diverso da quello chiesto
        {"variant": "PRICE"},   # price return invece di net return
        {"currency": "USD"},    # valuta diversa: i livelli NON sarebbero EUR
        {"code": None},         # metadato sparito = forma cambiata
        {"variant": None},
        {"currency": None},
    ],
)
def test_identity_mismatch_fails_loudly(kw):
    body = make_msci_json([(20260925, 1.0)], **kw)
    with pytest.raises(MsciFormatError):
        normalize(body, symbol="MSCI_ACWI_NR_EUR", index_code="892400")
