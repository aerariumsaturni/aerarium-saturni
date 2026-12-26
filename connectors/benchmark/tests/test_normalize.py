"""Test di normalize(): file Excel delle quote -> righe benchmark_prices.

Il file può cambiare senza preavviso: ogni cambio di forma o file vuoto deve far FALLIRE in
modo rumoroso (NavFormatError), mai scrivere righe inventate o tacere.
"""

from __future__ import annotations

import zlib
from datetime import date
from decimal import Decimal

import pytest

from connectors.benchmark import normalize as modulo
from connectors.benchmark.normalize import SOURCE_SSGA, NavFormatError, normalize
from connectors.benchmark.tests.conftest import make_xlsx

ISIN = "IE00TEST0001"
QUOTE = [("25-Sep-2026", 525.08), ("24-Sep-2026", 523.5)]


def _norm(contenuto: bytes, **kw):
    return normalize(contenuto, symbol="X", isin=ISIN, **kw)


def test_quote_in_righe_ordinate_nella_valuta_del_fondo():
    rows = _norm(make_xlsx(QUOTE)).rows
    assert [(r.date, r.close) for r in rows] == [
        (date(2026, 9, 24), Decimal("523.5")), (date(2026, 9, 25), Decimal("525.08"))]
    assert {(r.symbol, r.currency, r.source) for r in rows} == {("X", "USD", SOURCE_SSGA)}


def test_si_tiene_solo_la_finestra():
    rows = _norm(make_xlsx(QUOTE), start=date(2026, 9, 25)).rows
    assert [r.date for r in rows] == [date(2026, 9, 25)]


def test_un_giorno_senza_quota_si_salta():
    rows = _norm(make_xlsx([*QUOTE, ("23-Sep-2026", "-")])).rows
    assert [r.date for r in rows] == [date(2026, 9, 24), date(2026, 9, 25)]


def test_nessuna_quota_nella_finestra_fallisce():
    with pytest.raises(NavFormatError, match="nessuna quota"):
        _norm(make_xlsx(QUOTE), start=date(2026, 9, 26))
    with pytest.raises(NavFormatError, match="nessuna quota"):
        _norm(make_xlsx([]))


@pytest.mark.parametrize("contenuto", [b"", b"<html>Access denied</html>"])
def test_non_un_file_excel(contenuto):
    with pytest.raises(NavFormatError, match="forma"):
        _norm(contenuto)


def test_file_rovinato(monkeypatch):
    def rotto(*a):
        raise zlib.error("Error -3 while decompressing data")
    monkeypatch.setattr(modulo.zipfile.ZipFile, "read", rotto)
    with pytest.raises(NavFormatError, match="forma"):
        _norm(make_xlsx(QUOTE))


def test_fondo_o_valuta_diversi():
    with pytest.raises(NavFormatError, match="ISIN"):
        _norm(make_xlsx(QUOTE, isin="IE00TEST0002"))
    with pytest.raises(NavFormatError, match="NAV Currency"):
        _norm(make_xlsx(QUOTE, currency="EUR"))


def test_intestazione_cambiata():
    with pytest.raises(NavFormatError, match="Date"):
        _norm(make_xlsx(QUOTE, header=("Day", "Price")))


@pytest.mark.parametrize("quota", ["n/a", 0, -3.5, "NaN"])
def test_quota_non_valida(quota):
    with pytest.raises(NavFormatError, match="quota"):
        _norm(make_xlsx([("25-Sep-2026", quota)]))


@pytest.mark.parametrize("giorno", ["31-Feb-2026", "10-Set-2026"])
def test_data_non_valida(giorno):
    with pytest.raises(NavFormatError, match="data"):
        _norm(make_xlsx([(giorno, 1.0)]))


def test_file_enorme_rifiutato(monkeypatch):
    monkeypatch.setattr(modulo, "MAX_XML_BYTES", 10)
    with pytest.raises(NavFormatError, match="grande"):
        _norm(make_xlsx(QUOTE))
