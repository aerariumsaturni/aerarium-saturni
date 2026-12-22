"""The chat answers in the language the dashboard speaks (APP_LANGUAGE)."""

import pytest

from ai.chat import PROMPT_STADIO2, lingua_risposta, prompt_stadio1, prompt_stadio2
from ai.dsl import valida_intento
from analytics.categorie import CATEGORIE
from api.language import category_name


def test_the_explanation_prompt_asks_for_the_language_in_use(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    assert lingua_risposta() == "inglese"
    assert "Spiega in inglese" in prompt_stadio2()
    monkeypatch.setenv("APP_LANGUAGE", "it")
    assert lingua_risposta() == "italiano"
    assert "Spiega in italiano" in prompt_stadio2()
    assert "Spiega in italiano" in PROMPT_STADIO2          # the constant stays as it was


def test_the_router_writes_its_reason_in_the_language_in_use(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    assert "scritto in inglese" in prompt_stadio1()
    monkeypatch.setenv("APP_LANGUAGE", "it")
    assert "scritto in italiano" in prompt_stadio1()


def test_a_language_without_a_name_here_falls_back_to_english(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "klingon")
    assert lingua_risposta() == "inglese"


# --- categories: stored in Italian, shown in the language in use --------------------------

def _category_filter(op, value):
    return valida_intento({"filtri": [{"campo": "categoria", "op": op, "valore": value}]})["filtri"][0]["valore"]


@pytest.mark.parametrize("written", ["Groceries", "groceries", "Spesa alimentare", "spesa alimentare"])
@pytest.mark.parametrize("op", ["=", "!=", "contiene"])
def test_a_category_is_looked_up_by_its_stored_name(monkeypatch, op, written):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    assert _category_filter(op, written) == "Spesa alimentare"


def test_a_list_and_the_unknown_names(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    assert _category_filter("in", ["Eating out", "Viaggi"]) == ["Ristoranti e bar", "Viaggi"]
    assert _category_filter("=", "CARD_PAYMENT") == "CARD_PAYMENT"        # a technical one
    assert _category_filter("contiene", "aliment") == "aliment"           # a part of a name
    # only the category is translated: a shop may be called Groceries
    shop = valida_intento({"filtri": [{"campo": "controparte", "op": "=", "valore": "Groceries"}]})
    assert shop["filtri"][0]["valore"] == "Groceries"


def test_the_prompts_name_the_categories_both_ways(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "en")
    for prompt in (prompt_stadio1(), prompt_stadio2()):
        for stored in CATEGORIE:
            assert f'"{stored}": "{category_name(stored, "en")}"' in prompt
    monkeypatch.setenv("APP_LANGUAGE", "it")
    assert '"Spesa alimentare"' in prompt_stadio1()
    assert "Groceries" not in prompt_stadio1() + prompt_stadio2()
