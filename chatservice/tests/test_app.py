# Test del servizio host chatservice (SSE). Il motore e la pipeline NON sono
# qui l'oggetto del test (coperti in ai/tests/test_chat.py): qui si verifica
# solo il CONFEZIONAMENTO SSE e i codici d'errore di configurazione.
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import chatservice.app as appmod
from chatservice.app import app
from core import overrides


@pytest.fixture(autouse=True)
def _own_settings_folder(settings_folder):
    """Never the `config/` of the machine that runs the tests."""


class _ConnFinta:
    def close(self) -> None:  # il servizio chiude la conn a fine stream
        pass


def _finti_eventi(motore, conn, domanda, override=None):
    yield ("instradato", {"strumento": "riepilogo", "parametri": {"range": "YTD"}})
    yield ("dati", {"risultato": {"nav": 25000}})
    yield ("spiegazione", {"spiegazione": "Il patrimonio è 25.000 €."})
    yield ("fine", {})


def test_health():
    r = TestClient(app).get("/health")
    assert r.status_code == 200
    assert r.json()["stato"] == "ok"


def test_chat_sse_streaming(monkeypatch):
    monkeypatch.setattr(appmod, "_crea_motore", lambda: object())
    monkeypatch.setattr(appmod, "_apri_conn", lambda: _ConnFinta())
    monkeypatch.setattr(appmod, "eventi", _finti_eventi)

    r = TestClient(app).post("/chat", json={"domanda": "come va il portafoglio?"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    testo = r.text
    assert "event: instradato" in testo
    assert "event: dati" in testo
    assert "event: spiegazione" in testo
    assert "event: fine" in testo
    assert "25000" in testo


def test_chat_senza_motore(monkeypatch):
    monkeypatch.setattr(appmod, "_crea_motore", lambda: None)
    r = TestClient(app).post("/chat", json={"domanda": "x"})
    assert r.status_code == 503


def test_chat_domanda_vuota(monkeypatch):
    monkeypatch.setattr(appmod, "_crea_motore", lambda: object())
    r = TestClient(app).post("/chat", json={"domanda": "   "})
    assert r.status_code == 400


def test_chat_db_irraggiungibile(monkeypatch):
    """Se _apri_conn solleva, lo stream emette errore+fine invece di appendere."""

    def _boom():
        raise RuntimeError("DB giù")

    monkeypatch.setattr(appmod, "_crea_motore", lambda: object())
    monkeypatch.setattr(appmod, "_apri_conn", _boom)

    r = TestClient(app).post("/chat", json={"domanda": "come va?"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    testo = r.text
    assert "event: errore" in testo
    assert "event: fine" in testo
    assert '"tipo": "db"' in testo


# --- the settings page decides, .env comes second ------------------------------------------

@pytest.fixture
def engine_in_env(monkeypatch):
    """`.env` switches an engine on; the pipeline is replaced, and the engines it got are kept."""
    monkeypatch.setenv("AI_LLM_PROVIDER", "mock")
    monkeypatch.setattr(appmod, "_apri_conn", lambda: _ConnFinta())
    used = []

    def events(motore, conn, domanda, override=None):
        used.append(motore)
        yield ("fine", {})
    monkeypatch.setattr(appmod, "eventi", events)
    return used


def _ask():
    return TestClient(app).post("/chat", json={"domanda": "how is it going?"})


def test_none_chosen_on_the_page_stops_the_chat_at_the_next_question(engine_in_env):
    assert _ask().status_code == 200 and len(engine_in_env) == 1       # no file: .env counts
    overrides.save({"AI_LLM_PROVIDER": "none"})
    answer = _ask()
    assert (answer.status_code, answer.json()["codice"]) == (503, "chat_off")
    overrides.save({}, reset=["AI_LLM_PROVIDER"])
    assert _ask().status_code == 200 and len(engine_in_env) == 2


def test_the_settings_folder_is_the_one_beside_the_code_wherever_it_was_started(
        engine_in_env, monkeypatch, tmp_path):
    (tmp_path / "repo" / "config").mkdir(parents=True)
    monkeypatch.setattr(appmod, "ROOT", tmp_path / "repo")
    monkeypatch.setattr(overrides, "CONFIG_DIR", type(tmp_path)("config"))
    overrides.save({"AI_LLM_PROVIDER": "none"}, folder=tmp_path / "repo" / "config")
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    assert _ask().status_code == 503 and engine_in_env == []


@pytest.mark.parametrize("damage", ["corrupt", "refused"])
def test_a_settings_file_that_cannot_be_read_never_switches_the_engine_on(
        engine_in_env, monkeypatch, damage):
    overrides.save({"AI_LLM_PROVIDER": "none"})
    if damage == "corrupt":
        (overrides.CONFIG_DIR / "settings.json").write_text("{", encoding="utf-8")
    else:
        def denied(self, *a, **k):
            raise PermissionError("denied")
        monkeypatch.setattr(type(overrides.CONFIG_DIR), "read_text", denied)
    answer = _ask()
    assert (answer.status_code, answer.json()["codice"]) == (503, "chat_settings_unreadable")
    assert "config/settings.json" in answer.json()["errore"] and engine_in_env == []
