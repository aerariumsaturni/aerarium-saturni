# Test dell'interfaccia LLM astratta (stadio 2 del riepilogo mensile).
# Nessuna chiamata a servizi esterni: qui esistono SOLO il mock e la factory.

import json
import subprocess
from pathlib import Path

import pytest

from report.llm import MotoreClaudeCode, MotoreLLM, MotoreMock, crea_motore

FIXTURE = Path(__file__).parent / "fixtures" / "fact_pack_esempio.json"


@pytest.fixture()
def fact_pack() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- MotoreMock


def test_mock_rispetta_l_interfaccia() -> None:
    # Il Protocol è runtime_checkable: il mock deve soddisfarlo.
    assert isinstance(MotoreMock(), MotoreLLM)


def test_mock_restituisce_testo_non_vuoto(fact_pack: dict) -> None:
    commento = MotoreMock().commenta(fact_pack)
    assert isinstance(commento, str)
    assert commento.strip()


def test_mock_e_deterministico(fact_pack: dict) -> None:
    # Stesso fact-pack → stesso identico testo (nessuna casualità).
    motore = MotoreMock()
    assert motore.commenta(fact_pack) == motore.commenta(fact_pack)


def test_mock_e_parametrico_sul_fact_pack(fact_pack: dict) -> None:
    # Il testo deriva dal fact-pack: cita il mese e cambia se cambia l'input.
    motore = MotoreMock()
    commento = motore.commenta(fact_pack)
    assert fact_pack["meta"]["mese"] in commento

    altro = json.loads(json.dumps(fact_pack))
    altro["meta"]["mese"] = "2026-07"
    altro["anomalie"] = []
    assert motore.commenta(altro) != commento


def test_mock_cita_il_numero_di_anomalie(fact_pack: dict) -> None:
    # Il conteggio è DERIVATO dal fact-pack (2 anomalie nella fixture),
    # non un numero inventato.
    commento = MotoreMock().commenta(fact_pack)
    assert "2 anomalie" in commento


def test_mock_regge_un_fact_pack_scarno() -> None:
    # Sezioni null non devono far esplodere il mock (contratto: sezione → null).
    scarno = {"meta": {"mese": "2026-05"}, "patrimonio": None, "anomalie": None}
    commento = MotoreMock().commenta(scarno)
    assert "2026-05" in commento


# --------------------------------------------------------------- crea_motore


def test_factory_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPORT_LLM_PROVIDER", "mock")
    motore = crea_motore()
    assert isinstance(motore, MotoreMock)


def test_factory_env_assente_da_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REPORT_LLM_PROVIDER", raising=False)
    assert crea_motore() is None


@pytest.mark.parametrize("valore", ["none", "NONE", "", "  none  "])
def test_factory_none_esplicito(monkeypatch: pytest.MonkeyPatch, valore: str) -> None:
    monkeypatch.setenv("REPORT_LLM_PROVIDER", valore)
    assert crea_motore() is None


@pytest.mark.parametrize("provider", ["ollama", "OLLAMA"])
def test_factory_provider_reale_non_implementato(
    monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    # Ollama potrebbe arrivare in futuro: deve fallire in modo chiaro.
    monkeypatch.setenv("REPORT_LLM_PROVIDER", provider)
    with pytest.raises(NotImplementedError, match="ollama"):
        crea_motore()


@pytest.mark.parametrize("provider", ["claude", "Claude"])
def test_factory_claude(monkeypatch: pytest.MonkeyPatch, provider: str) -> None:
    # Il motore Claude Code headless esiste (prototipo 2026-07-13, via Max).
    monkeypatch.setenv("REPORT_LLM_PROVIDER", provider)
    motore = crea_motore()
    assert isinstance(motore, MotoreClaudeCode)
    assert isinstance(motore, MotoreLLM)


# ------------------------------------------------------- MotoreClaudeCode
# Nessuna chiamata reale: subprocess.run è sempre monkeypatchato.


class _RunFinto:
    """Cattura l'invocazione e restituisce un CompletedProcess pilotato."""

    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = "",
                 exc: Exception | None = None) -> None:
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr
        self.exc = exc
        self.chiamate: list[dict] = []

    def __call__(self, args, **kwargs):  # firma compatibile con subprocess.run
        self.chiamate.append({"args": args, **kwargs})
        if self.exc is not None:
            raise self.exc
        return subprocess.CompletedProcess(
            args, self.returncode, stdout=self.stdout, stderr=self.stderr
        )


def _stdout_ok(testo: str = "Cose positive: tutto ok.") -> str:
    return json.dumps({"result": testo, "is_error": False})


def test_claude_commenta_happy_path(
    monkeypatch: pytest.MonkeyPatch, fact_pack: dict
) -> None:
    monkeypatch.setenv("APP_LANGUAGE", "it")
    finto = _RunFinto(stdout=_stdout_ok("Cose positive: mese regolare."))
    monkeypatch.setattr(subprocess, "run", finto)
    commento = MotoreClaudeCode().commenta(fact_pack)
    assert commento == "Cose positive: mese regolare."

    chiamata = finto.chiamate[0]
    args = chiamata["args"]
    # Invocazione headless attesa: -p + output json + modello
    # PINNATO; NIENTE --bare (non legge il token OAuth).
    assert "-p" in args and "--output-format" in args and "json" in args
    assert "--model" in args
    assert "--bare" not in args
    # Il prompt dell'analista viaggia come SYSTEM PROMPT (senza la sezione
    # Input, che descrive lo stdin) — il modello e' l'analista, non l'agente.
    sistema = args[args.index("--system-prompt") + 1]
    assert "analista finanziario" in sistema
    assert "### Input" not in sistema and "{fact_pack_json}" not in sistema
    # Il fact-pack e' il messaggio utente, su stdin (lungo: niente limiti argv).
    assert chiamata["input"] == json.dumps(fact_pack, ensure_ascii=False, indent=2)
    # cwd NEUTRA: lanciato dal repo, `claude -p` caricherebbe i file di contesto del progetto e
    # risponderebbe da agente di progetto (preambolo + domande — visto dal
    # vivo). Sentinella: mai la cwd del repo.
    cwd = str(chiamata.get("cwd") or "")
    assert cwd and not Path(cwd).resolve().is_relative_to(Path(__file__).resolve().parents[2])


def test_claude_modello_e_binario_da_env(
    monkeypatch: pytest.MonkeyPatch, fact_pack: dict
) -> None:
    monkeypatch.setenv("REPORT_CLAUDE_MODEL", "claude-test-1")
    monkeypatch.setenv("REPORT_CLAUDE_BIN", "/usr/local/bin/claude-x")
    finto = _RunFinto(stdout=_stdout_ok())
    monkeypatch.setattr(subprocess, "run", finto)
    MotoreClaudeCode().commenta(fact_pack)
    args = finto.chiamate[0]["args"]
    assert args[0] == "/usr/local/bin/claude-x"
    assert args[args.index("--model") + 1] == "claude-test-1"


def test_claude_exit_code_non_zero(
    monkeypatch: pytest.MonkeyPatch, fact_pack: dict
) -> None:
    finto = _RunFinto(stdout="", returncode=1, stderr="auth scaduta")
    monkeypatch.setattr(subprocess, "run", finto)
    with pytest.raises(RuntimeError, match="auth scaduta"):
        MotoreClaudeCode().commenta(fact_pack)


def test_claude_is_error_nel_payload(
    monkeypatch: pytest.MonkeyPatch, fact_pack: dict
) -> None:
    finto = _RunFinto(stdout=json.dumps({"result": "boom", "is_error": True}))
    monkeypatch.setattr(subprocess, "run", finto)
    with pytest.raises(RuntimeError, match="is_error"):
        MotoreClaudeCode().commenta(fact_pack)


def test_claude_risultato_vuoto(
    monkeypatch: pytest.MonkeyPatch, fact_pack: dict
) -> None:
    finto = _RunFinto(stdout=json.dumps({"result": "   ", "is_error": False}))
    monkeypatch.setattr(subprocess, "run", finto)
    with pytest.raises(RuntimeError, match="vuot"):
        MotoreClaudeCode().commenta(fact_pack)


def test_claude_stdout_non_json(
    monkeypatch: pytest.MonkeyPatch, fact_pack: dict
) -> None:
    finto = _RunFinto(stdout="not-json")
    monkeypatch.setattr(subprocess, "run", finto)
    with pytest.raises(RuntimeError, match="JSON"):
        MotoreClaudeCode().commenta(fact_pack)


def test_claude_timeout(
    monkeypatch: pytest.MonkeyPatch, fact_pack: dict
) -> None:
    finto = _RunFinto(exc=subprocess.TimeoutExpired(cmd="claude", timeout=1))
    monkeypatch.setattr(subprocess, "run", finto)
    # Il timeout diventa RuntimeError: a monte scatta il fail-soft di run.py
    # (email senza commento), MAI un'attesa infinita nel job schedulato.
    with pytest.raises(RuntimeError, match="[Tt]imeout"):
        MotoreClaudeCode().commenta(fact_pack)


def test_factory_provider_sconosciuto_fallisce_forte(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Errore esplicito, non silenzio: un typo in .env non deve passare inosservato.
    monkeypatch.setenv("REPORT_LLM_PROVIDER", "gpt-locale")
    with pytest.raises(ValueError, match="gpt-locale"):
        crea_motore()


# ------------------------------------------ factory unica con ai.llm (T4)

def test_report_anthropic_api_da_report_provider(monkeypatch):
    from ai.llm import MotoreAnthropicApiTesto
    from report.llm import MotoreTestoPerReport
    monkeypatch.delenv("AI_LLM_PROVIDER", raising=False)
    monkeypatch.setenv("REPORT_LLM_PROVIDER", "anthropic-api")
    motore = crea_motore()
    assert isinstance(motore, MotoreTestoPerReport)
    assert isinstance(motore._motore, MotoreAnthropicApiTesto)
    assert isinstance(motore, MotoreLLM)


def test_report_anthropic_api_da_ai_provider_solo(monkeypatch):
    from ai.llm import MotoreAnthropicApiTesto
    monkeypatch.delenv("REPORT_LLM_PROVIDER", raising=False)
    monkeypatch.setenv("AI_LLM_PROVIDER", "anthropic-api")
    assert isinstance(crea_motore()._motore, MotoreAnthropicApiTesto)


def test_report_anthropic_api_usa_prompt_e_fact_pack(monkeypatch):
    class _Finto:
        def genera(self, sistema, messaggio):
            self.visto = (sistema, messaggio)
            return "commento"
    from report.llm import MotoreTestoPerReport
    finto = _Finto()
    assert MotoreTestoPerReport(finto).commenta({"meta": {"mese": "2026-01"}}) == "commento"
    assert "Final constraint" in finto.visto[0]
    assert "2026-01" in finto.visto[1]


def test_prompt_follows_the_language(monkeypatch):
    from report.llm import MotoreClaudeCode
    monkeypatch.setenv("APP_LANGUAGE", "it")
    italiano = MotoreClaudeCode._prompt_di_sistema()
    assert "analista finanziario" in italiano and "Vincolo finale" in italiano
    monkeypatch.setenv("APP_LANGUAGE", "en")
    inglese = MotoreClaudeCode._prompt_di_sistema()
    assert "financial analyst" in inglese and "Final constraint" in inglese
    for testo in (italiano, inglese):
        assert "### Input" not in testo and "{fact_pack_json}" not in testo
        assert "prompt:begin" not in testo and "prompt:end" not in testo


def test_mock_comment_in_both_languages(monkeypatch):
    from report.llm import MotoreMock
    fp = {"meta": {"mese": "2026-01"}, "patrimonio": {"delta_pct": 1.5}, "anomalie": []}
    monkeypatch.setenv("APP_LANGUAGE", "en")
    assert "Good things: change in net worth in the month: 1.5%" in MotoreMock().commenta(fp)
    monkeypatch.setenv("APP_LANGUAGE", "it")
    assert "Cose positive: variazione del patrimonio del mese: 1.5%" in MotoreMock().commenta(fp)


def test_report_percorsi_claude_none_invariati(monkeypatch):
    monkeypatch.delenv("AI_LLM_PROVIDER", raising=False)
    monkeypatch.setenv("REPORT_LLM_PROVIDER", "claude")
    assert isinstance(crea_motore(), MotoreClaudeCode)
    monkeypatch.setenv("REPORT_LLM_PROVIDER", "none")
    assert crea_motore() is None
