"""Test di analytics/valuta.py — la regola UNICA di conversione alla lettura.

Casi numerici:
  * R(CHF, venerdì) = fixing del venerdì; sabato e domenica -> fixing del venerdì;
  * data antecedente al primo fixing -> None (mai 1:1 inventato);
  * 5.000 CHF nativi in vista CHF = 5.000,00 ESATTO (scorciatoia nativa);
  * in vista EUR l'importo e' amount_base invariato (identita' sul registro);
  * EUR->EUR identita'.
"""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from analytics import valuta as v


def _conn_fx(rows: list[tuple[str, str, float]]) -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.execute(
        "CREATE TABLE fx_rates (id INTEGER PRIMARY KEY, currency TEXT NOT NULL, "
        "date TEXT NOT NULL, rate_to_eur NUMERIC NOT NULL, UNIQUE(currency, date))"
    )
    c.executemany(
        "INSERT INTO fx_rates (currency, date, rate_to_eur) VALUES (?, ?, ?)", rows
    )
    c.commit()
    return c


# 2026-09-24 = giovedi', 2026-09-25 = venerdi', 26/27 = weekend
_FX = [
    ("CHF", "1999-01-04", 1.6168),
    ("CHF", "2026-09-24", 0.9409),
    ("CHF", "2026-09-25", 0.9412),
    ("USD", "2026-09-25", 1.1700),
]


@pytest.fixture()
def conn():
    c = _conn_fx(_FX)
    yield c
    c.close()


def test_rate_giorno_esatto(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    assert conv.rate(date(2026, 9, 24)) == pytest.approx(0.9409, abs=0)
    assert conv.rate(date(2026, 9, 25)) == 0.9412


def test_rate_weekend_usa_il_venerdi(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    assert conv.rate(date(2026, 9, 26)) == 0.9412   # sabato
    assert conv.rate(date(2026, 9, 27)) == 0.9412   # domenica
    assert conv.fixing_date(date(2026, 9, 27)) == date(2026, 9, 25)


def test_rate_prima_del_primo_fixing_e_none(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    assert conv.rate(date(1998, 12, 31)) is None
    assert conv.fixing_date(date(1998, 12, 31)) is None


def test_nativo_chf_in_vista_chf_e_esatto(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    # amount_base volutamente "sporco" (convenzione IBKR): non deve contare
    assert conv.valore(5000.0, "CHF", 5400.1234, date(2025, 3, 10)) == 5000.0


def test_non_nativo_in_vista_chf_usa_il_fixing(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    assert conv.valore(100.0, "EUR", 100.0, date(2026, 9, 26)) == pytest.approx(94.12)
    # USD in vista CHF passa dall'EUR (pivot): amount_base x R(CHF)
    assert conv.valore(117.0, "USD", 100.0, date(2026, 9, 25)) == pytest.approx(94.12)


def test_vista_eur_e_identita_su_amount_base(conn):
    conv = v.Convertitore.da_db(conn, "EUR")
    # anche per una riga nativa CHF la vista EUR resta amount_base, bit per bit
    assert conv.valore(5000.0, "CHF", 5400.1234, date(2025, 3, 10)) == 5400.1234
    assert conv.valore(12.5, "EUR", 12.5, date(2026, 1, 1)) == 12.5
    assert conv.da_eur(1234.5678, date(2026, 1, 1)) == 1234.5678
    assert conv.rate(date(1900, 1, 1)) == 1.0


def test_vista_eur_non_tocca_il_db():
    # nessuna tabella fx_rates: la vista EUR non deve nemmeno leggerla
    c = sqlite3.connect(":memory:")
    conv = v.Convertitore.da_db(c, "EUR")
    assert conv.da_eur(10.0, date(2026, 1, 1)) == 10.0


def test_importo_eur_mancante_e_none(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    assert conv.valore(10.0, "USD", None, date(2026, 9, 25)) is None
    assert conv.da_eur(None, date(2026, 9, 25)) is None


def test_ccy_non_ammessa_e_errore():
    with pytest.raises(v.ValutaNonAmmessa):
        v.risolvi_ccy("XYZ", env={})
    with pytest.raises(v.ValutaNonAmmessa):
        v.risolvi_ccy("CHF'; DROP TABLE x;--", env={})


def test_risolvi_ccy_default_e_lista_da_env():
    assert v.risolvi_ccy(None, env={"DISPLAY_CCY_DEFAULT": "CHF"}) == "CHF"
    assert v.risolvi_ccy("chf", env={}) == "CHF"
    env = {"DISPLAY_CCY_ALLOWED": "CHF,EUR,USD"}
    assert v.risolvi_ccy("USD", env=env) == "USD"
    with pytest.raises(v.ValutaNonAmmessa):
        v.risolvi_ccy("USD", env={})


def test_default_senza_configurazione_e_eur():
    # without DISPLAY_CCY_DEFAULT the dashboard opens in EUR, the ledger currency
    assert v.risolvi_ccy(None, env={}) == "EUR"
    assert v.valute_ammesse(env={}) == ("EUR", "CHF")


def test_fixing_vecchio_segnala_stale(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    # fixing del 25/09; dato del 30/09 -> 5 giorni: non ancora stale
    assert conv.stale(date(2026, 9, 30)) is False
    # dato del 05/10 -> 10 giorni dal fixing: stale
    assert conv.stale(date(2026, 10, 5)) is True
    assert v.Convertitore.da_db(conn, "EUR").stale(date(2030, 1, 1)) is False
