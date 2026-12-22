"""Test dell'estrazione geometrica (funzioni PURE: nessun PDF, nessun pdfplumber).

Le coordinate sintetiche replicano quelle del PDF:
colonna Importo allineata a destra con x1 ~ 588; importi DENTRO le descrizioni
("DI EUR 31,95") con x1 <= 540; soglia congelata AMOUNT_COL_MIN_X1 = 550.
"""

from __future__ import annotations

import pytest

from connectors.buddybankpdf.extract import (
    AMOUNT_COL_MIN_X1,
    Line,
    cluster_words,
    words_to_line,
)


def w(text: str, x0: float, x1: float, top: float) -> dict:
    """Parola sintetica nel formato di pdfplumber.extract_words()."""
    return {"text": text, "x0": x0, "x1": x1, "top": top}


# --- cluster_words: raggruppamento in righe visuali per baseline (top) --------------

def test_cluster_words_groups_same_baseline():
    words = [
        w("03.02.2019", 30, 80, 100.0),
        w("65,00", 560, 588, 100.5),      # stessa baseline (entro tolleranza)
        w("ACCREDITI", 30, 75, 108.0),    # riga successiva
        w("VARI", 78, 100, 108.2),
    ]
    lines = cluster_words(words)
    assert [[x["text"] for x in ln] for ln in lines] == [
        ["03.02.2019", "65,00"], ["ACCREDITI", "VARI"]]


def test_cluster_words_orders_by_top_then_x0():
    # ordine di arrivo mescolato: il clustering deve riordinare per top e per x0
    words = [
        w("VARI", 78, 100, 108.0),
        w("65,00", 560, 588, 100.0),
        w("ACCREDITI", 30, 75, 108.0),
        w("03.02.2019", 30, 80, 100.0),
    ]
    lines = cluster_words(words)
    assert [[x["text"] for x in ln] for ln in lines] == [
        ["03.02.2019", "65,00"], ["ACCREDITI", "VARI"]]


def test_cluster_words_empty():
    assert cluster_words([]) == []


# --- words_to_line: separazione della colonna Importo per coordinate ---------------

def test_amount_on_opening_baseline_is_separated():
    # il caso che pypdf fondeva: importo sulla stessa baseline dell'apertura
    line = words_to_line([
        w("21.06.2019", 30, 80, 100), w("19.06.2019", 85, 135, 100),
        w("7100-40022-5560-11", 140, 230, 100),
        w("-31,95", 555, 588, 100),
    ])
    assert line == Line(text="21.06.2019 19.06.2019 7100-40022-5560-11",
                        amount="-31,95")


def test_amount_inside_description_stays_in_text():
    # "DI EUR 31,95" è PARTE della descrizione (x1 <= 540): NON è la colonna Importo
    line = words_to_line([
        w("CARTA", 30, 60, 200), w("*0001", 63, 90, 200), w("DI", 93, 103, 200),
        w("EUR", 106, 126, 200), w("31,95", 129, 155, 200),
    ])
    assert line == Line(text="CARTA *0001 DI EUR 31,95", amount=None)


def test_standalone_amount_line():
    line = words_to_line([w("1.250,00", 545, 588, 300)])
    assert line == Line(text="", amount="1.250,00")


def test_right_aligned_non_amount_word_stays_in_text():
    # "42" del footer 'Pagina 42 di 42' è a destra ma NON è un importo italiano
    line = words_to_line([
        w("Pagina", 480, 510, 828), w("42", 513, 523, 828),
        w("di", 526, 534, 828), w("42", 537, 588, 828),
    ])
    assert line == Line(text="Pagina 42 di 42", amount=None)


def test_amount_left_of_threshold_not_captured_as_column():
    # importo italiano ma con x1 sotto soglia: resta testo (colonna descrizione)
    line = words_to_line([w("15,00", 300, 330, 400)])
    assert line == Line(text="15,00", amount=None)
    assert AMOUNT_COL_MIN_X1 > 540  # la soglia deve stare sopra le descrizioni


def test_two_amounts_in_column_fail_loud():
    # due parole-importo nella colonna sulla stessa riga: struttura inattesa
    with pytest.raises(ValueError):
        words_to_line([
            w("1,00", 550, 565, 500), w("2,00", 570, 588, 500),
        ])
