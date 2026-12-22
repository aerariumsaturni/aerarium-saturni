# Test del motore `anthropic-api` (ai/llm.py). Nessuna chiamata reale:
# urllib.request.urlopen è sempre monkeypatchato.

import io
import json
import logging
import urllib.error

import pytest

from ai import llm
from ai.llm import MotoreAnthropicApiTesto, MotoreTesto, crea_motore_testo, genera_json

CANARY = "sk-ant-CANARY-0123456789abcdef"


class _Risposta:
    def __init__(self, corpo: dict, status: int = 200) -> None:
        self._raw = json.dumps(corpo).encode()
        self.status = status

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _UrlopenFinto:
    def __init__(self, risposta=None, exc: Exception | None = None) -> None:
        self.risposta, self.exc = risposta, exc
        self.richieste: list = []
        self.timeout = None

    def __call__(self, req, timeout=None, **kw):
        self.richieste.append(req)
        self.timeout = timeout
        if self.exc is not None:
            raise self.exc
        return self.risposta


def _ok(testo: str = "ciao") -> _Risposta:
    return _Risposta({
        "id": "msg_1", "type": "message", "role": "assistant",
        "content": [{"type": "thinking", "thinking": ""},
                    {"type": "text", "text": testo}],
        "stop_reason": "end_turn",
    })


@pytest.fixture(autouse=True)
def _chiave(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", CANARY)
    monkeypatch.delenv("AI_ANTHROPIC_MODEL", raising=False)
    monkeypatch.delenv("AI_ANTHROPIC_TIMEOUT_S", raising=False)


def _patch(monkeypatch, finto):
    monkeypatch.setattr(llm.urllib.request, "urlopen", finto)
    return finto


def test_richiesta_headers_e_corpo(monkeypatch):
    finto = _patch(monkeypatch, _UrlopenFinto(_ok("risposta")))
    assert MotoreAnthropicApiTesto().genera("SIS", "MSG") == "risposta"
    req = finto.richieste[0]
    assert req.full_url == "https://api.anthropic.com/v1/messages"
    assert req.get_method() == "POST"
    h = {k.lower(): v for k, v in req.header_items()}
    assert h["x-api-key"] == CANARY
    assert h["anthropic-version"] == "2023-06-01"
    assert h["content-type"] == "application/json"
    corpo = json.loads(req.data)
    assert corpo["model"] == llm.ANTHROPIC_MODEL_DEFAULT
    assert corpo["system"] == "SIS"
    assert corpo["messages"] == [{"role": "user", "content": "MSG"}]
    assert corpo["max_tokens"] > 0
    assert finto.timeout == llm.ANTHROPIC_TIMEOUT_DEFAULT_S


def test_modello_e_timeout_da_settings(monkeypatch):
    monkeypatch.setenv("AI_ANTHROPIC_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("AI_ANTHROPIC_TIMEOUT_S", "7")
    finto = _patch(monkeypatch, _UrlopenFinto(_ok()))
    MotoreAnthropicApiTesto().genera("s", "m")
    assert json.loads(finto.richieste[0].data)["model"] == "claude-sonnet-5-5"
    assert finto.timeout == 7


def test_concatena_solo_blocchi_text(monkeypatch):
    r = _Risposta({"content": [{"type": "text", "text": "a"},
                               {"type": "thinking", "thinking": "x"},
                               {"type": "text", "text": "b"}]})
    _patch(monkeypatch, _UrlopenFinto(r))
    assert MotoreAnthropicApiTesto().genera("s", "m") == "ab"


def test_risposta_vuota_errore(monkeypatch):
    _patch(monkeypatch, _UrlopenFinto(_Risposta({"content": []})))
    with pytest.raises(RuntimeError, match="vuota"):
        MotoreAnthropicApiTesto().genera("s", "m")


def test_chiave_mancante(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    finto = _patch(monkeypatch, _UrlopenFinto(_ok()))
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        MotoreAnthropicApiTesto().genera("s", "m")
    assert finto.richieste == []


def _http_error(status: int, corpo: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://api.anthropic.com/v1/messages", status, "err", {},
        io.BytesIO(corpo.encode()),
    )


def test_non_200_errore_redatto_senza_chiave(monkeypatch):
    corpo = json.dumps({"type": "error", "error": {
        "type": "authentication_error", "message": f"invalid x-api-key {CANARY}"}})
    _patch(monkeypatch, _UrlopenFinto(exc=_http_error(401, corpo)))
    with pytest.raises(RuntimeError) as info:
        MotoreAnthropicApiTesto().genera("s", "m")
    testo = str(info.value)
    assert "401" in testo
    assert CANARY not in testo
    assert CANARY not in repr(info.value)


def test_errore_di_rete_redatto(monkeypatch):
    exc = urllib.error.URLError(f"boom {CANARY}")
    _patch(monkeypatch, _UrlopenFinto(exc=exc))
    with pytest.raises(RuntimeError) as info:
        MotoreAnthropicApiTesto().genera("s", "m")
    assert CANARY not in str(info.value)


def test_timeout_errore(monkeypatch):
    _patch(monkeypatch, _UrlopenFinto(exc=TimeoutError("timed out")))
    with pytest.raises(RuntimeError, match="timeout"):
        MotoreAnthropicApiTesto().genera("s", "m")


def test_json_non_valido(monkeypatch):
    class _Rotta(_Risposta):
        def read(self):
            return b"<html>"
    _patch(monkeypatch, _UrlopenFinto(_Rotta({})))
    with pytest.raises(RuntimeError, match="JSON"):
        MotoreAnthropicApiTesto().genera("s", "m")


def test_la_chiave_non_finisce_nei_log(monkeypatch, caplog):
    _patch(monkeypatch, _UrlopenFinto(_ok()))
    with caplog.at_level(logging.DEBUG):
        MotoreAnthropicApiTesto().genera("s", "m")
    assert CANARY not in caplog.text


def test_settings_registrati():
    from core import settings
    elenco = {s.key: s for s in settings.all_settings()}
    assert elenco["ANTHROPIC_API_KEY"].secret is True
    assert elenco["ANTHROPIC_API_KEY"].default is None
    assert elenco["AI_ANTHROPIC_MODEL"].secret is False
    assert elenco["AI_ANTHROPIC_TIMEOUT_S"].type == "int"


def test_factory_anthropic_api(monkeypatch):
    monkeypatch.setenv("AI_LLM_PROVIDER", "anthropic-api")
    motore = crea_motore_testo()
    assert isinstance(motore, MotoreAnthropicApiTesto)
    assert isinstance(motore, MotoreTesto)


def test_genera_json_funziona(monkeypatch):
    _patch(monkeypatch, _UrlopenFinto(_ok('```json\n{"a": 1}\n```')))
    assert genera_json(MotoreAnthropicApiTesto(), "s", "m") == {"a": 1}


def test_percorsi_esistenti_invariati(monkeypatch):
    from ai.llm import MotoreClaudeCodeTesto, MotoreTestoMock
    for valore, atteso in (("none", None), ("mock", MotoreTestoMock),
                           ("claude", MotoreClaudeCodeTesto)):
        monkeypatch.setenv("AI_LLM_PROVIDER", valore)
        r = crea_motore_testo()
        assert (r is None) if atteso is None else isinstance(r, atteso)
    monkeypatch.setenv("AI_LLM_PROVIDER", "ollama")
    with pytest.raises(NotImplementedError):
        crea_motore_testo()
    monkeypatch.setenv("AI_LLM_PROVIDER", "boh")
    with pytest.raises(ValueError, match="anthropic-api"):
        crea_motore_testo()


@pytest.mark.parametrize("valore", ["abc", "0", "-5"])
def test_timeout_non_valido_errore_chiaro(monkeypatch, valore):
    monkeypatch.setenv("AI_ANTHROPIC_TIMEOUT_S", valore)
    finto = _patch(monkeypatch, _UrlopenFinto(_ok()))
    with pytest.raises(RuntimeError, match="AI_ANTHROPIC_TIMEOUT_S"):
        MotoreAnthropicApiTesto().genera("s", "m")
    assert finto.richieste == []


@pytest.mark.parametrize("exc", [
    __import__("http.client").client.IncompleteRead(b"x"),
    __import__("http.client").client.RemoteDisconnected(f"gone {CANARY}"),
])
def test_http_exception_diventa_runtime_error_redatto(monkeypatch, exc):
    _patch(monkeypatch, _UrlopenFinto(exc=exc))
    with pytest.raises(RuntimeError) as info:
        MotoreAnthropicApiTesto().genera("s", "m")
    assert CANARY not in str(info.value)


def test_env_example_non_ha_ai_llm_provider_attivo():
    # AI_LLM_PROVIDER attivo in un .env copiato dal template oscurerebbe
    # REPORT_LLM_PROVIDER: deve restare commentato.
    from pathlib import Path
    testo = (Path(__file__).resolve().parents[2] / ".env.example").read_text(encoding="utf-8")
    assert not [r for r in testo.splitlines() if r.startswith("AI_LLM_PROVIDER=")]


def test_errore_provider_sconosciuto_nomina_la_chiave_impostata(monkeypatch):
    monkeypatch.delenv("AI_LLM_PROVIDER", raising=False)
    monkeypatch.setenv("REPORT_LLM_PROVIDER", "boh")
    with pytest.raises(ValueError, match="REPORT_LLM_PROVIDER sconosciuto"):
        crea_motore_testo()
    monkeypatch.setenv("AI_LLM_PROVIDER", "boh2")
    with pytest.raises(ValueError, match="AI_LLM_PROVIDER sconosciuto"):
        crea_motore_testo()
