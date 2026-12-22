# Test del motore testuale condiviso (ai/llm.py). Nessuna chiamata reale:
# subprocess.run è sempre monkeypatchato (regola ferma: la suite non parla
# col mondo esterno — il provider claude non si usa mai nei test).

import json
import subprocess
from pathlib import Path

import pytest

from ai.llm import (
    MotoreClaudeCodeTesto,
    MotoreTesto,
    MotoreTestoMock,
    crea_motore_testo,
    genera_json,
)


class _RunFinto:
    """Cattura l'invocazione e restituisce un CompletedProcess pilotato."""

    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = "",
                 exc: Exception | None = None) -> None:
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr
        self.exc = exc
        self.chiamate: list[dict] = []

    def __call__(self, args, **kwargs):
        self.chiamate.append({"args": args, **kwargs})
        if self.exc is not None:
            raise self.exc
        return subprocess.CompletedProcess(
            args, self.returncode, stdout=self.stdout, stderr=self.stderr
        )


def _stdout_ok(testo: str) -> str:
    return json.dumps({"result": testo, "is_error": False})


# ------------------------------------------------------------------- mock

def test_mock_rispetta_l_interfaccia() -> None:
    assert isinstance(MotoreTestoMock(), MotoreTesto)


def test_mock_deterministico() -> None:
    a = MotoreTestoMock().genera("sys", "msg")
    b = MotoreTestoMock().genera("sys", "msg")
    assert a == b and "[MOCK]" in a


# ------------------------------------------------------- MotoreClaudeCodeTesto

def test_genera_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    finto = _RunFinto(stdout=_stdout_ok("risposta"))
    monkeypatch.setattr(subprocess, "run", finto)
    testo = MotoreClaudeCodeTesto().genera("SISTEMA-X", "MESSAGGIO-Y")
    assert testo == "risposta"

    chiamata = finto.chiamate[0]
    args = chiamata["args"]
    assert "-p" in args and "--output-format" in args and "json" in args
    assert "--model" in args and "--bare" not in args
    assert args[args.index("--system-prompt") + 1] == "SISTEMA-X"
    assert chiamata["input"] == "MESSAGGIO-Y"
    # cwd NEUTRA: mai il repo (la CLI caricherebbe i file di contesto del progetto).
    cwd = str(chiamata.get("cwd") or "")
    assert cwd and not Path(cwd).resolve().is_relative_to(Path(__file__).resolve().parents[2])


def test_genera_env_ai_prioritaria_su_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REPORT_CLAUDE_MODEL", "modello-report")
    monkeypatch.setenv("AI_CLAUDE_MODEL", "modello-ai")
    finto = _RunFinto(stdout=_stdout_ok("ok"))
    monkeypatch.setattr(subprocess, "run", finto)
    MotoreClaudeCodeTesto().genera("s", "m")
    args = finto.chiamate[0]["args"]
    assert args[args.index("--model") + 1] == "modello-ai"


def test_genera_fallback_env_report(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AI_CLAUDE_MODEL", raising=False)
    monkeypatch.setenv("REPORT_CLAUDE_MODEL", "modello-report")
    finto = _RunFinto(stdout=_stdout_ok("ok"))
    monkeypatch.setattr(subprocess, "run", finto)
    MotoreClaudeCodeTesto().genera("s", "m")
    args = finto.chiamate[0]["args"]
    assert args[args.index("--model") + 1] == "modello-report"


def test_genera_exit_non_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    finto = _RunFinto(returncode=1, stderr="auth scaduta")
    monkeypatch.setattr(subprocess, "run", finto)
    with pytest.raises(RuntimeError, match="auth scaduta"):
        MotoreClaudeCodeTesto().genera("s", "m")


def test_genera_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    finto = _RunFinto(exc=subprocess.TimeoutExpired(cmd="claude", timeout=1))
    monkeypatch.setattr(subprocess, "run", finto)
    with pytest.raises(RuntimeError, match="[Tt]imeout"):
        MotoreClaudeCodeTesto().genera("s", "m")


def test_genera_risposta_vuota(monkeypatch: pytest.MonkeyPatch) -> None:
    finto = _RunFinto(stdout=json.dumps({"result": " ", "is_error": False}))
    monkeypatch.setattr(subprocess, "run", finto)
    with pytest.raises(RuntimeError, match="vuota"):
        MotoreClaudeCodeTesto().genera("s", "m")


# ------------------------------------------------------------------ factory

def test_factory_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AI_LLM_PROVIDER", raising=False)
    monkeypatch.delenv("REPORT_LLM_PROVIDER", raising=False)
    assert crea_motore_testo() is None


def test_factory_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_LLM_PROVIDER", "claude")
    assert isinstance(crea_motore_testo(), MotoreClaudeCodeTesto)


def test_factory_fallback_report(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AI_LLM_PROVIDER", raising=False)
    monkeypatch.setenv("REPORT_LLM_PROVIDER", "mock")
    assert isinstance(crea_motore_testo(), MotoreTestoMock)


def test_factory_ollama_non_implementato(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_LLM_PROVIDER", "ollama")
    with pytest.raises(NotImplementedError):
        crea_motore_testo()


def test_factory_sconosciuto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_LLM_PROVIDER", "gpt-locale")
    with pytest.raises(ValueError, match="gpt-locale"):
        crea_motore_testo()


# --------------------------------------------------------------- genera_json

class _MotoreFisso:
    def __init__(self, testo: str) -> None:
        self._testo = testo

    def genera(self, sistema: str, messaggio: str) -> str:
        return self._testo


def test_genera_json_puro() -> None:
    out = genera_json(_MotoreFisso('{"a": 1}'), "s", "m")
    assert out == {"a": 1}


def test_genera_json_con_fence_markdown() -> None:
    out = genera_json(_MotoreFisso('```json\n[{"id": 3}]\n```'), "s", "m")
    assert out == [{"id": 3}]


def test_genera_json_invalido() -> None:
    with pytest.raises(RuntimeError, match="JSON"):
        genera_json(_MotoreFisso("non-json"), "s", "m")
