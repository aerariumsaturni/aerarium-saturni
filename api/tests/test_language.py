"""The API carries the language of the dashboard (APP_LANGUAGE) and writes its own texts in it.

Stream C of the public release: the web reads the language from the API answer the layout
already fetches (`/api/valute`), the settings page changes it without a restart, and the
notes the API sends (assumptions, rules, errors) come out of `core.i18n` catalogs.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.tests.test_cassa import OGGI, build_conn as build_cassa_conn
from api.tests.test_fire import conn as fire_conn  # noqa: F401  (fixture)
from api.tests.test_savings import conn as savings_conn  # noqa: F401  (fixture)
from api.cassa import get_cassa
from core import i18n, overrides

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def english(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "en")


@pytest.fixture()
def italian(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "it")


# ---------------------------------------------------------------- how the language reaches the web

def test_the_language_and_the_time_zone_are_among_the_values_the_api_reads():
    assert "APP_LANGUAGE" in overrides.API_KEYS
    assert "APP_TIMEZONE" in overrides.API_KEYS


def test_compose_gives_the_api_the_language_and_the_time_zone():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    api = compose.split("\n  api:\n", 1)[1].split("\n  web:\n", 1)[0]
    assert "APP_LANGUAGE: ${APP_LANGUAGE:-en}" in api
    assert "APP_TIMEZONE: ${APP_TIMEZONE:-UTC}" in api


def test_valute_answer_carries_language_and_time_zone(monkeypatch):
    monkeypatch.delenv("APP_LANGUAGE", raising=False)
    monkeypatch.delenv("APP_TIMEZONE", raising=False)
    with TestClient(app) as client:
        body = client.get("/api/valute").json()
        assert body["language"] == "en"            # nothing says otherwise: English
        assert body["timezone"] == "UTC"
        assert {"default", "allowed"} <= set(body)  # the answer the selector reads is unchanged
        monkeypatch.setenv("APP_LANGUAGE", "it")
        monkeypatch.setenv("APP_TIMEZONE", "Europe/Rome")
        body = client.get("/api/valute").json()
        assert (body["language"], body["timezone"]) == ("it", "Europe/Rome")


def test_a_language_saved_from_the_page_is_served_at_the_next_request(settings_folder, monkeypatch):
    monkeypatch.delenv("APP_LANGUAGE", raising=False)
    monkeypatch.setattr(overrides, "CONFIG_DIR", settings_folder / "api")   # the API's mount
    with TestClient(app) as client:
        assert client.get("/api/valute").json()["language"] == "en"
        overrides.save({"APP_LANGUAGE": "it"}, folder=settings_folder)
        assert client.get("/api/valute").json()["language"] == "it"
        overrides.save({}, reset=["APP_LANGUAGE"], folder=settings_folder)
        assert client.get("/api/valute").json()["language"] == "en"


def test_a_language_without_a_catalog_is_never_served(monkeypatch):
    monkeypatch.setenv("APP_LANGUAGE", "klingon")
    with TestClient(app) as client:
        assert client.get("/api/valute").json()["language"] == "en"


# ---------------------------------------------------------------- the catalogs of the API

def test_the_api_catalogs_are_complete_and_agree():
    import api  # noqa: F401  (registers api/locales)
    assert i18n.catalog_problems() == []
    locales = ROOT / "api" / "locales"
    en = json.loads((locales / "en.json").read_text(encoding="utf-8"))
    it = json.loads((locales / "it.json").read_text(encoding="utf-8"))
    assert set(en) == set(it) and len(en) > 20


def test_every_category_has_an_english_name():
    from analytics.categorie import CATEGORIE
    from api.language import category_name
    for stored in CATEGORIE:
        assert category_name(stored, "it") == stored
        assert category_name(stored, "en") != ""
    assert category_name("Spesa alimentare", "en") == "Groceries"
    assert category_name("Non categorizzato", "en") == "Uncategorized"
    assert category_name("Una categoria nuova", "en") == "Una categoria nuova"


# ---------------------------------------------------------------- notes in the language in use

def test_fire_assumptions_in_english(fire_conn, english):
    from api.queries import get_fire
    text = " ".join(get_fire(fire_conn)["assumptions"]).lower()
    assert "real terms" in text and "monte carlo" in text and "60 years" in text
    assert "reali" not in text and "anni" not in text


def test_fire_assumptions_in_italian_keep_todays_words(fire_conn, italian):
    from api.queries import get_fire
    text = " ".join(get_fire(fire_conn)["assumptions"])
    assert "Tutti i numeri sono in termini REALI" in text
    assert "oltre 60 anni lo scenario è dichiarato non raggiungibile" in text
    assert "Numero FIRE = spese annue × 25" in text


def test_savings_rules_in_both_languages(savings_conn, english, monkeypatch):
    from api.queries import get_savings
    en = " ".join(get_savings(savings_conn, "MAX")["rules_notes"])
    assert "internal transfers" in en and "Interactive Brokers" in en
    monkeypatch.setenv("APP_LANGUAGE", "it")
    it = " ".join(get_savings(savings_conn, "MAX")["rules_notes"])
    assert "giroconti interni" in it and "Interactive Brokers" in it


def test_benchmark_portfolio_label_follows_the_language(english, monkeypatch):
    from api.language import portfolio_label
    assert portfolio_label() == "Portfolio (TWR)"
    monkeypatch.setenv("APP_LANGUAGE", "it")
    assert portfolio_label() == "Portafoglio (TWR)"


def test_errors_the_page_shows_are_in_the_language(english, monkeypatch):
    from api.cassa import correggi_movimento
    with pytest.raises(ValueError, match="outside the taxonomy"):
        correggi_movimento(build_cassa_conn(), "EUR", 1, "Nope")
    monkeypatch.setenv("APP_LANGUAGE", "it")
    with pytest.raises(ValueError, match="fuori tassonomia"):
        correggi_movimento(build_cassa_conn(), "EUR", 1, "Nope")


# ---------------------------------------------------------------- search matches both names

def test_search_matches_a_category_by_its_italian_and_english_name(english):
    conn = build_cassa_conn()
    by_it = [m["id"] for m in get_cassa(conn, "CHF", q="alimentare", oggi=OGGI)["movements"]]
    by_en = [m["id"] for m in get_cassa(conn, "CHF", q="grocer", oggi=OGGI)["movements"]]
    assert by_it and by_it == by_en
    assert {m["counterparty"] for m in get_cassa(conn, "CHF", q="grocer", oggi=OGGI)["movements"]} == {"Coop"}


def test_search_by_text_and_amount_is_unchanged(english):
    conn = build_cassa_conn()
    assert [m["counterparty"] for m in get_cassa(conn, "CHF", q="migros", oggi=OGGI)["movements"]] \
        == ["Migros Restaurant"]
    assert [m["counterparty"] for m in get_cassa(conn, "EUR", q="250", oggi=OGGI)["movements"]] == ["Coop"]
