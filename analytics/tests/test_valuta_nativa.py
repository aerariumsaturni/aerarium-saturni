"""Test di analytics/valuta.py nella versione nativo-prima (ogni importo dichiara la sua valuta).

Casi numerici dell'accettazione:
  * 100 CHF -> CHF = 100 ESATTO;
  * CHF -> EUR = x / R(CHF, d); EUR -> CHF = x * R(CHF, d);
  * USD -> CHF = x / R(USD, d) * R(CHF, d) (cambio incrociato via EUR);
  * sabato -> fixing del venerdi'; data < 1999-01-04 -> None;
  * `valore_riga`: i 4 rami nell'ordine della regola;
  * proprieta': su righe a base EUR la regola nuova == la regola precedente (solo EUR) bit per bit;
  * `scegli_serie_nav`: una riga per data, nativa preferita, EUR come ripiego,
    ordine alfabetico per una terza valuta;
  * caricamento pigro: una query per valuta per richiesta; `fx_stale` multi-valuta.
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta

import pytest

from analytics import valuta as v

# 2026-09-25 = venerdi', 26/27 = weekend; primo fixing BCE storico 1999-01-04
_FX = [
    ("CHF", "1999-01-04", 1.6168),
    ("CHF", "2026-09-24", 0.9409),
    ("CHF", "2026-09-25", 0.9412),
    ("USD", "1999-01-04", 1.1789),
    ("USD", "2026-09-24", 1.1650),
    ("USD", "2026-09-25", 1.1700),
    ("JPY", "2026-09-25", 172.5),
]
VEN = date(2026, 9, 25)
SAB = date(2026, 9, 26)


class _ConnContata:
    """Connessione sqlite che conta le query su fx_rates (caricamento pigro)."""

    def __init__(self, rows):
        self._c = sqlite3.connect(":memory:")
        self._c.execute(
            "CREATE TABLE fx_rates (currency TEXT NOT NULL, date TEXT NOT NULL, "
            "rate_to_eur NUMERIC NOT NULL, UNIQUE(currency, date))")
        self._c.executemany(
            "INSERT INTO fx_rates (currency, date, rate_to_eur) VALUES (?, ?, ?)", rows)
        self.query_fx: list[str] = []

    def cursor(self):
        conta = self

        class _Cur:
            def __init__(self, cur):
                self._cur = cur

            def execute(self, sql, *a):
                if "fx_rates" in sql:
                    conta.query_fx.append(sql)
                return self._cur.execute(sql, *a)

            def fetchall(self):
                return self._cur.fetchall()

        return _Cur(self._c.cursor())


@pytest.fixture()
def conn():
    return _ConnContata(_FX)


# --- converti -----------------------------------------------------------------

def test_chf_in_vista_chf_e_esatto(conn):
    assert v.Convertitore.da_db(conn, "CHF").converti(100.0, "CHF", VEN) == 100.0


def test_chf_in_vista_eur_divide_per_r_chf(conn):
    conv = v.Convertitore.da_db(conn, "EUR")
    assert conv.converti(100.0, "CHF", VEN) == 100.0 / 0.9412


def test_eur_in_vista_chf_moltiplica_per_r_chf(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    assert conv.converti(100.0, "EUR", VEN) == 100.0 * 0.9412


def test_usd_in_vista_chf_passa_dal_pivot_eur(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    assert conv.converti(117.0, "USD", VEN) == 117.0 / 1.1700 * 0.9412


def test_sabato_usa_il_fixing_del_venerdi(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    assert conv.converti(117.0, "USD", SAB) == conv.converti(117.0, "USD", VEN)
    assert v.Convertitore.da_db(conn, "EUR").converti(100.0, "CHF", SAB) == 100.0 / 0.9412
    assert conv.fixing_di("USD", SAB) == VEN


def test_prima_del_primo_fixing_e_none(conn):
    prima = date(1999, 1, 3)
    assert v.Convertitore.da_db(conn, "CHF").converti(1.0, "EUR", prima) is None
    assert v.Convertitore.da_db(conn, "EUR").converti(1.0, "CHF", prima) is None
    assert v.Convertitore.da_db(conn, "CHF").converti(1.0, "USD", prima) is None
    # e il 1999-01-04 esiste
    assert v.Convertitore.da_db(conn, "CHF").converti(1.0, "EUR", date(1999, 1, 4)) == 1.6168


def test_cambio_incrociato_con_un_solo_fixing_mancante_e_none(conn):
    # JPY ha solo il fixing del 25/09: il 24/09 manca -> None, mai 1:1
    conv = v.Convertitore.da_db(conn, "CHF")
    assert conv.converti(1000.0, "JPY", date(2026, 9, 24)) is None
    assert conv.converti(None, "EUR", VEN) is None


def test_valuta_sconosciuta_e_none_non_uno_a_uno(conn):
    conv = v.Convertitore.da_db(conn, "EUR")
    assert conv.converti(10.0, "XXX", VEN) is None
    assert conv.converti(10.0, "", VEN) is None


# --- valore_riga: i 4 rami nell'ordine della regola -----------------------------------

def test_ramo_1_scorciatoia_di_base(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    # base gia' in CHF: si usa la base anche se la riga e' in USD
    assert conv.valore_riga(117.0, "USD", 93.3, "CHF", VEN) == 93.3


def test_ramo_2_scorciatoia_nativa(conn):
    conv = v.Convertitore.da_db(conn, "EUR")
    # versamento in EUR su una riga a base CHF: in vista EUR vale l'importo versato
    assert conv.valore_riga(500.0, "EUR", 470.6, "CHF", VEN) == 500.0


def test_ramo_3_conversione_dalla_base(conn):
    conv = v.Convertitore.da_db(conn, "EUR")
    # dividendo USD a base CHF in vista EUR: base_CHF / R(CHF)
    assert conv.valore_riga(2.5, "USD", 2.0, "CHF", VEN) == 2.0 / 0.9412


def test_ramo_4_senza_base_e_senza_nativa_utile_e_none(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    assert conv.valore_riga(117.0, "USD", None, "EUR", VEN) is None
    assert conv.valore_riga(None, "CHF", None, "EUR", VEN) is None


def test_l_ordine_conta_base_prima_della_nativa(conn):
    # riga CHF a base EUR in vista EUR: vince la BASE (registro), non il nativo.
    # E' cio' che rende la vista EUR identica alla regola precedente bit per bit.
    conv = v.Convertitore.da_db(conn, "EUR")
    assert conv.valore_riga(5000.0, "CHF", 5400.1234, "EUR", VEN) == 5400.1234


# --- proprieta': base EUR -> identico alla regola precedente ------------------------------------

def _valore_solo_eur(conv: v.Convertitore, nativo, valuta, eur, d):
    """Copia letterale della regola precedente (solo EUR), come riferimento."""
    if conv.is_eur:
        return eur
    if nativo is not None and (valuta or "").strip().upper() == conv.ccy:
        return nativo
    if eur is None:
        return None
    r = conv.rate(d)
    return None if r is None else eur * r


@pytest.mark.parametrize("ccy", ["EUR", "CHF"])
def test_proprieta_base_eur_identica_alla_regola_solo_eur_su_righe_casuali(conn, ccy):
    rnd = random.Random(20261010)
    conv = v.Convertitore.da_db(conn, ccy)
    diff = 0
    for _ in range(5000):
        valuta = rnd.choice(["EUR", "CHF", "USD", "JPY", "MXN"])
        nativo = round(rnd.uniform(-5000, 5000), 4)
        base = round(nativo * rnd.uniform(0.5, 1.5), 4) if valuta != "EUR" else nativo
        d = date(1998, 12, 25) + timedelta(days=rnd.randint(0, 10200))
        nuovo = conv.valore_riga(nativo, valuta, base, "EUR", d)
        if nuovo != _valore_solo_eur(conv, nativo, valuta, base, d):
            diff += 1
        assert conv.valore(nativo, valuta, base, d) == nuovo  # involucro
    assert diff == 0


# --- caricamento pigro e fx_stale multi-valuta --------------------------------------

def test_una_query_per_valuta_per_richiesta(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    assert len(conn.query_fx) == 1                      # CHF subito
    for _ in range(50):
        conv.converti(1.0, "USD", VEN)
        conv.converti(1.0, "EUR", VEN)
    assert len(conn.query_fx) == 2                      # + USD alla prima richiesta


def test_vista_eur_su_registro_eur_non_legge_fx_rates(conn):
    conv = v.Convertitore.da_db(conn, "EUR")
    assert conv.valore_riga(10.0, "USD", 8.5, "EUR", VEN) == 8.5
    assert conn.query_fx == []
    assert conv.stato_fixing(VEN) == (False, None)


def test_codice_valuta_validato_prima_del_sql(conn):
    conv = v.Convertitore.da_db(conn, "EUR")
    assert conv.converti(1.0, "CHF'; DROP TABLE fx_rates;--", VEN) is None
    assert all("DROP" not in q for q in conn.query_fx)


def test_fx_stale_considera_ogni_fixing_usato(conn):
    conv = v.Convertitore.da_db(conn, "EUR")
    tardi = date(2026, 10, 9)   # 14 giorni dopo l'ultimo fixing CHF
    assert conv.stato_fixing(tardi) == (False, None)    # nessuna conversione ancora
    conv.converti(100.0, "CHF", tardi)
    stale, fd = conv.stato_fixing(tardi)
    assert stale is True and fd == VEN


def test_fx_stale_vista_chf_come_nella_regola_solo_eur(conn):
    conv = v.Convertitore.da_db(conn, "CHF")
    assert conv.stato_fixing(date(2026, 9, 30)) == (False, VEN)
    assert conv.stato_fixing(date(2026, 10, 5)) == (True, VEN)
    assert conv.stato_fixing(date(2026, 9, 30))[0] == conv.stale(date(2026, 9, 30))


# --- scegli_serie_nav ---------------------------------------------------------------

def test_scegli_serie_nav_una_riga_per_data_nativa_prima():
    righe = [
        (date(2025, 12, 31), "EUR", 100.0),
        (date(2026, 1, 2), "EUR", 101.0),
        (date(2026, 1, 2), "CHF", 94.0),
        (date(2026, 9, 26), "CHF", 99.0),
    ]
    chf = v.scegli_serie_nav(righe, "CHF")
    assert [(r[0], r[1]) for r in chf] == [
        (date(2025, 12, 31), "EUR"), (date(2026, 1, 2), "CHF"), (date(2026, 9, 26), "CHF")]
    eur = v.scegli_serie_nav(righe, "EUR")
    assert [(r[0], r[1]) for r in eur] == [
        (date(2025, 12, 31), "EUR"), (date(2026, 1, 2), "EUR"), (date(2026, 9, 26), "CHF")]
    # una riga per data = numero di date distinte
    assert len(chf) == len(eur) == len({r[0] for r in righe})


def test_scegli_serie_nav_ripiego_eur_poi_alfabetico():
    righe = [
        ("2026-03-01", "USD", 1.0), ("2026-03-01", "GBP", 2.0), ("2026-03-01", "EUR", 3.0),
        ("2026-03-02", "USD", 4.0), ("2026-03-02", "GBP", 5.0),
    ]
    scelte = v.scegli_serie_nav(righe, "CHF")
    assert [(r[1], r[2]) for r in scelte] == [("EUR", 3.0), ("GBP", 5.0)]


def test_scegli_serie_nav_ordinata_e_deterministica():
    righe = [("2026-01-03", "CHF", 3.0), ("2026-01-01", "EUR", 1.0), ("2026-01-02", "CHF", 2.0)]
    a = v.scegli_serie_nav(righe, "EUR")
    b = v.scegli_serie_nav(list(reversed(righe)), "EUR")
    assert a == b and [r[2] for r in a] == [1.0, 2.0, 3.0]
