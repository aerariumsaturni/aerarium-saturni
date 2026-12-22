"""Test unitari di analytics/spese.py. Solo dati sintetici."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from analytics.bank_movements import B_INCOME, B_INTERNAL, B_SPENDING
from analytics.spese import (
    NON_CATEGORIZZATO,
    TIPO_FISSA,
    TIPO_VARIABILE,
    Movimento,
    categoria_spesa,
    conto_vecchio,
    corrisponde,
    curva_cumulata,
    curva_media,
    delta_pct,
    etichette_conti,
    freschezza,
    media_variabili,
    medie_categorie,
    mesi_precedenti,
    per_categoria,
    saldo_ricostruito,
    serie_saldi,
    sposta_mese,
    tipo_spesa,
    totali_mese,
    valida_mese,
)


def _spesa(d, v, cat="Spesa alimentare", tipo=TIPO_VARIABILE):
    return Movimento(data=d, importo=-v, bucket=B_SPENDING, categoria=cat, tipo=tipo)


# --- mappa fisse/variabili -----------------------------------------------------------

@pytest.mark.parametrize("cat", ["Affitto", "Assicurazioni", "Casa e utenze",
                                 "Abbonamenti e digitale"])
def test_categorie_fisse(cat):
    assert tipo_spesa(cat, "Qualcuno", "qualcosa") == TIPO_FISSA


@pytest.mark.parametrize("cat", ["Spesa alimentare", "Ristoranti e bar", "Trasporti",
                                 "Salute e benessere", "Altro", NON_CATEGORIZZATO,
                                 "Categoria mai vista"])
def test_tutto_il_resto_e_variabile(cat):
    assert tipo_spesa(cat, "Negozio", "acquisto") == TIPO_VARIABILE


@pytest.mark.parametrize("cp,desc", [
    ("SBB CFF FFS", "Halbtax Abo"),
    ("Azienda Trasporti Esempio", "Abbonamento mensile"),
])
def test_abbonamenti_trasporto_sono_fissi(cp, desc):
    assert tipo_spesa("Trasporti", cp, desc) == TIPO_FISSA


@pytest.mark.parametrize("cp,desc", [
    ("Helsana Versicherungen AG", "Praemie"),
    (None, "Cassa malati ottobre"),
])
def test_assicurazioni_dal_testo_non_piu_qui(cp, desc):
    # le casse malati le categorizzano le regole seed in «Assicurazioni»
    # (fissa per categoria); spese.py non le indovina piu' dal testo.
    assert tipo_spesa("Salute e benessere", cp, desc) == TIPO_VARIABILE
    assert tipo_spesa("Assicurazioni", cp, desc) == TIPO_FISSA


@pytest.mark.parametrize("cp,desc", [
    ("Farmacia Centrale", None), ("SBB CFF FFS", "Biglietto Esempio"),
    ("Aboca srl", None), ("Lacssa", None),
])
def test_parola_intera_non_falsi_positivi(cp, desc):
    assert tipo_spesa("Trasporti", cp, desc) == TIPO_VARIABILE


def test_categoria_spesa():
    assert categoria_spesa("Viaggi") == "Viaggi"
    assert categoria_spesa(None) == NON_CATEGORIZZATO
    assert categoria_spesa("  ") == NON_CATEGORIZZATO


# --- calendario ----------------------------------------------------------------------

def test_mesi():
    assert mesi_precedenti("2026-03") == ["2025-09", "2025-10", "2025-11", "2025-12",
                                          "2026-01", "2026-02"]
    assert sposta_mese("2026-01", -1) == "2025-12"
    assert sposta_mese("2025-12", 1) == "2026-01"
    for bad in ("2026-13", "2026-3", "26-03", "2026-00", "abc", ""):
        with pytest.raises(ValueError):
            valida_mese(bad)


# --- aggregati -------------------------------------------------------------------------

def _storico():
    movs = []
    for i, ym in enumerate(["2025-12", "2026-01", "2026-02"]):
        y, m = int(ym[:4]), int(ym[5:])
        movs.append(_spesa(date(y, m, 1), 1000, "Casa e utenze", TIPO_FISSA))
        movs.append(_spesa(date(y, m, 10), 100 + 10 * i))
        movs.append(Movimento(date(y, m, 25), 3000, B_INCOME))
        movs.append(Movimento(date(y, m, 26), -500, B_INTERNAL))
    movs.append(_spesa(date(2026, 3, 5), 60))
    movs.append(_spesa(date(2026, 3, 7), 40, "Viaggi"))
    return movs


def test_totali_mese_escludono_interni():
    t = totali_mese(_storico(), "2026-01")
    assert t == {"fisse": 1000, "variabili": 110, "totale": 1110, "entrate": 3000}


def test_medie_sui_soli_mesi_coperti():
    movs = _storico()
    medie, usati = medie_categorie(movs, "2026-03")
    # 6 mesi prima di marzo, coperti solo 3 (dic-feb): niente zeri inventati
    assert usati == ["2025-12", "2026-01", "2026-02"]
    assert medie["Spesa alimentare"] == pytest.approx(110)
    assert medie["Casa e utenze"] == pytest.approx(1000)
    assert "Viaggi" not in medie
    assert media_variabili(movs, usati) == pytest.approx(110)
    assert medie_categorie(movs, "2025-12") == ({}, [])
    assert media_variabili(movs, []) is None


def test_categoria_assente_in_mese_coperto_vale_zero():
    movs = _storico() + [_spesa(date(2026, 2, 3), 90, "Viaggi")]
    medie, _ = medie_categorie(movs, "2026-03")
    assert medie["Viaggi"] == pytest.approx(30)


def test_delta_pct():
    assert delta_pct(150, 100) == pytest.approx(0.5)
    assert delta_pct(0, 100) == pytest.approx(-1.0)
    assert delta_pct(10, None) is None
    assert delta_pct(10, 0) is None


def test_per_categoria():
    assert per_categoria(_storico(), "2026-03") == {"Spesa alimentare": 60, "Viaggi": 40}


def test_curve_cumulate():
    movs = _storico()
    c = curva_cumulata(movs, "2026-03", fino_al_giorno=10)
    assert len(c) == 31
    assert c[3] == 0 and c[4] == 60 and c[6] == 100 and c[9] == 100
    assert c[10] is None and c[30] is None
    piena = curva_cumulata(movs, "2026-01")
    assert piena[-1] == 110  # le fisse non entrano
    media = curva_media(movs, ["2025-12", "2026-01", "2026-02"], 31)
    assert media[8] == 0 and media[9] == pytest.approx(110)
    # febbraio (28 giorni) resta fermo al suo totale nei giorni 29-31
    assert media[30] == pytest.approx(110)
    assert curva_media(movs, [], 31) is None


# --- conti ------------------------------------------------------------------------------

def test_freschezza_e_stale():
    oggi = date(2026, 3, 20)
    assert freschezza([date(2026, 3, 18), None, date(2026, 3, 19)]) == date(2026, 3, 19)
    assert freschezza([None]) is None
    assert not conto_vecchio(date(2026, 3, 18), oggi)  # 48 h
    assert conto_vecchio(date(2026, 3, 17), oggi)
    assert conto_vecchio(None, oggi)


def test_etichette_senza_identificativi_tecnici():
    e = etichette_conti([(15, "Revolut", "EUR"), (10, "Revolut", "EUR"),
                         (12, "Revolut", "CHF"), (48, "Buddy Bank", "EUR")])
    assert e == {10: "Revolut EUR", 15: "Revolut EUR #2", 12: "Revolut CHF",
                 48: "Buddy Bank EUR"}


def test_saldi_ricostruiti():
    movs = [(date(2026, 3, 10), -50.0), (date(2026, 3, 12), 200.0), (date(2026, 3, 16), -30.0)]
    as_of = date(2026, 3, 15)
    assert saldo_ricostruito(1000, as_of, movs, as_of) == 1000
    assert saldo_ricostruito(1000, as_of, movs, date(2026, 3, 11)) == 800
    assert saldo_ricostruito(1000, as_of, movs, date(2026, 3, 9)) == 850
    assert saldo_ricostruito(1000, as_of, movs, date(2026, 3, 16)) == 970
    giorni = [date(2026, 3, 8) + timedelta(days=k) for k in range(10)]
    assert serie_saldi(1000, as_of, movs, giorni) == [
        saldo_ricostruito(1000, as_of, movs, d) for d in giorni]


# --- ricerca -------------------------------------------------------------------------------

def test_ricerca():
    assert corrisponde(None, ("x",), (1.0,))
    assert corrisponde("migros", ("MIGROS Exämple", None), (-48.35,))
    assert corrisponde("Exämple", (None, "migros exämple"), ())
    assert not corrisponde("coop", ("Migros", None), (-48.35,))
    assert corrisponde("48.35", ("Migros",), (-48.35,))
    assert corrisponde("48,3", ("Migros",), (-48.35,))
    assert corrisponde("1'234.5", ("x",), (-1234.50,))
    assert not corrisponde("99", ("x",), (-48.35,))


@pytest.mark.parametrize("q", ["1,234.50", "1.234,50", "1'234.50", "1 234,50", "1,234", "1.234",
                               "1234.5", "1234,50", "-1,234.50", "\u22121.234,50"])
def test_search_finds_an_amount_written_with_either_language_s_grouping(q):
    assert corrisponde(q, ("x",), (-1234.50,))
    assert not corrisponde(q, ("x",), (-48.35,))


def test_search_in_the_millions_and_refused_shapes():
    assert corrisponde("1,234,567.89", ("x",), (1234567.89,))
    assert corrisponde("1.234.567,89", ("x",), (1234567.89,))
    for q in ("1,23,4", "12,34.5", "1.2.3", "1,234.567"):
        assert not corrisponde(q, ("x",), (1234.5, 12.34, 1.23, 1234567.0))
