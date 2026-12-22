"""Test della categoria effettiva: precedenza manuale > regola > ai."""

from __future__ import annotations

import sqlite3

import pytest

from ai.categorize import CATEGORIE_AI, PROMPT_SISTEMA
from analytics.categorie import (
    CATEGORIE,
    COLONNE_CATEGORIA,
    categoria_effettiva,
    categoria_valida,
    colonne_categoria,
    descrivi_fonte,
    sql_categoria_effettiva,
    sql_fonte_categoria,
)


def test_tassonomia_unica_e_nuove_categorie():
    assert CATEGORIE_AI is CATEGORIE          # una sola fonte
    assert "Affitto" in CATEGORIE and "Assicurazioni" in CATEGORIE
    assert len(set(CATEGORIE)) == len(CATEGORIE)
    assert "- Affitto" in PROMPT_SISTEMA and "- Assicurazioni" in PROMPT_SISTEMA
    assert categoria_valida("Affitto") and not categoria_valida("affitto")
    assert not categoria_valida(None)


@pytest.mark.parametrize("m,r,a,atteso", [
    ("Affitto", "Casa e utenze", "Altro", ("Affitto", "manuale")),
    (None, "Assicurazioni", "Salute e benessere", ("Assicurazioni", "regola")),
    ("", "  ", "Viaggi", ("Viaggi", "ai")),
    (None, None, None, (None, None)),
])
def test_precedenza_python(m, r, a, atteso):
    assert categoria_effettiva(m, r, a) == atteso


def _conn(colonne=COLONNE_CATEGORIA):
    c = sqlite3.connect(":memory:")
    extra = "".join(f", {col} TEXT" for col in sorted(colonne))
    c.execute(f"CREATE TABLE transactions (id INTEGER PRIMARY KEY, category TEXT{extra})")
    return c


def test_precedenza_sql_coincide_con_python():
    c = _conn()
    righe = [
        (1, "CARD", "Affitto", "Casa e utenze", "Altro"),
        (2, "CARD", None, "Assicurazioni", "Salute e benessere"),
        (3, "CARD", "", None, "Viaggi"),
        (4, "CARD", None, None, None),
    ]
    c.executemany("INSERT INTO transactions (id, category, category_manual, category_rule, "
                  "category_ai) VALUES (?, ?, ?, ?, ?)", righe)
    col = colonne_categoria(c)
    assert col == COLONNE_CATEGORIA
    q = (f"SELECT id, {sql_categoria_effettiva(col)}, {sql_fonte_categoria(col)}, "
         f"{sql_categoria_effettiva(col, fallback_tecnica=True)} FROM transactions t ORDER BY id")
    for (i, cat, fonte, con_tec), r in zip(c.execute(q).fetchall(), righe):
        assert (cat, fonte) == categoria_effettiva(r[2], r[3], r[4])
        assert con_tec == (cat or "CARD")


def test_db_non_migrato_degrada():
    c = _conn(colonne={"category_ai"})          # solo migr. 005
    assert colonne_categoria(c) == frozenset({"category_ai"})
    assert sql_categoria_effettiva({"category_ai"}) == "NULLIF(t.category_ai, '')"
    assert sql_categoria_effettiva(set()) == "NULL"
    assert sql_fonte_categoria(set()) == "NULL"
    assert sql_categoria_effettiva(set(), fallback_tecnica=True) == "t.category"
    assert "category_ai" in descrivi_fonte({"category_ai"}, fallback_tecnica=True)
