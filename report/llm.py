# Stadio 2 del riepilogo mensile: narrativa AI dietro interfaccia astratta.
#
# Il motore LLM NON calcola e NON vede il database: riceve SOLO il fact-pack
# (versione 1) e restituisce un commento testuale. La scelta del motore reale (Claude API vs Ollama) è
# delegata a `ai.llm`: qui esistono solo l'interfaccia, un mock
# deterministico per test/dry-run e la factory che legge la configurazione.
#
# Configurazione (niente segreti nel codice, tutto via variabili d'ambiente):
#   AI_LLM_PROVIDER = none | mock | claude | anthropic-api | ollama
#   (fallback REPORT_LLM_PROVIDER; la factory delega a ai.llm.crea_motore_testo)
#   - assente, vuoto o "none" → nessun motore (fail-soft a monte: l'email parte
#     comunque senza commento AI, vedi report/run.py)
#   - "mock"                  → MotoreMock (test e dry-run)
#   - "claude"                → MotoreClaudeCode: CLI headless `claude -p` con
#     la subscription Max (modo senza costi API)
#   - "anthropic-api"         → Anthropic Messages API (ai.llm, ANTHROPIC_API_KEY)
#   - "ollama"                → NON ancora implementato

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol, runtime_checkable

from core import settings
from core.i18n import t
import report  # noqa: F401 — registra i cataloghi di report/locales
from api.language import category_name
from ai.llm import (
    MotoreClaudeCodeTesto,
    MotoreTesto,
    MotoreTestoMock,
    crea_motore_testo,
)

# Nome della variabile d'ambiente letta dalla factory.
ENV_PROVIDER = "REPORT_LLM_PROVIDER"
# La meccanica CLI (binario, modello, timeout, invocazione headless) vive nel
# motore CONDIVISO ai/llm.py — env AI_CLAUDE_* con fallback su REPORT_CLAUDE_*.

# Il prompt di sistema vive accanto al codice (versionato, riusabile dai test), un file per lingua:
# `prompts/analyst.<lingua>.md`; una lingua senza file usa l'inglese.
PROMPTS = Path(__file__).parent / "prompts"
_MARK_INIZIO = "<!-- prompt:begin -->"
_MARK_FINE = "<!-- prompt:end -->"


def _rinforzo_finale(lang: str | None = None) -> str:
    """Rinforzo anti-deriva (la CLI tende ad aggiungere preambolo e domanda finale): il commento deve essere SOLO il commento."""
    return f"\n### {t('report.llm.final_heading', lang)}\n{t('report.llm.final_constraint', lang)}"


def _prompt_path(lang: str) -> Path:
    for candidato in (lang, lang.split("-")[0], "en"):
        percorso = PROMPTS / f"analyst.{candidato}.md"
        if percorso.exists():
            return percorso
    return PROMPTS / "analyst.en.md"


def _fact_json(fact_pack: dict) -> str:
    """The fact-pack as the engine reads it: the categories have the names of the language in
    use, because the comment repeats them. The fact-pack itself does not change."""
    spese = fact_pack.get("spese")
    if spese and spese.get("per_categoria"):
        voci = [{**v, "categoria": category_name(str(v.get("categoria") or ""))}
                for v in spese["per_categoria"]]
        fact_pack = {**fact_pack, "spese": {**spese, "per_categoria": voci}}
    return json.dumps(fact_pack, ensure_ascii=False, indent=2)


@runtime_checkable
class MotoreLLM(Protocol):
    """Interfaccia unica dei motori di narrativa: fact-pack → commento."""

    def commenta(self, fact_pack: dict) -> str:
        """Restituisce il commento testuale (italiano) sul mese chiuso."""
        ...


class MotoreMock:
    """Motore finto e deterministico per test e dry-run.

    Il testo è costruito SOLO da valori presenti nel fact-pack (stesso vincolo
    anti-allucinazione del motore reale): stesso input → stesso output.
    """

    def commenta(self, fact_pack: dict) -> str:
        meta = fact_pack.get("meta") or {}
        mese = meta.get("mese") or t("report.llm.mock.unknown_month")

        patrimonio = fact_pack.get("patrimonio") or {}
        delta_pct = patrimonio.get("delta_pct")
        if delta_pct is None:
            riga_patrimonio = t("report.llm.mock.networth_missing")
        else:
            riga_patrimonio = t("report.llm.mock.networth", pct=delta_pct)

        anomalie = fact_pack.get("anomalie") or []
        if anomalie:
            riga_anomalie = t("report.llm.mock.anomalies", count=len(anomalie))
        else:
            riga_anomalie = t("report.llm.mock.no_anomalies")

        return "\n".join(
            [
                t("report.llm.mock.header", month=mese),
                t("report.llm.mock.positive", line=riga_patrimonio),
                t("report.llm.mock.watch", line=riga_anomalie),
                t("report.llm.mock.improve"),
            ]
        )


class MotoreClaudeCode:
    """Motore reale: Claude Code CLI in modalità headless (`claude -p`).

    Con un abbonamento Claude (nessun costo API): l'autenticazione è quella
    dell'ambiente — login interattivo, oppure `CLAUDE_CODE_OAUTH_TOKEN` da
    `claude setup-token` su un server senza browser.
    Prerequisito privacy: toggle «Help improve Claude» OFF.

    Scelte implementative:
    - prompt via STDIN: il fact-pack serializzato può essere lungo, niente
      limiti argv; `claude -p` legge lo stdin come prompt;
    - `--output-format json`: risposta strutturata, si estrae `result` e si
      fallisce forte su `is_error`;
    - modello PINNATO via env (default Sonnet): mai l'alias di default della
      CLI, che cambia nel tempo;
    - NIENTE `--bare`: il bare mode NON legge il token OAuth; quando `--bare`
      diventerà il default di `-p` (annunciato), qui andrà aggiunta la
      disattivazione esplicita — il test sull'invocazione fa da sentinella;
    - timeout duro: superato → RuntimeError → fail-soft del job a monte
      (email coi soli numeri), mai un job schedulato appeso.
    """

    def commenta(self, fact_pack: dict) -> str:
        sistema = self._prompt_di_sistema()
        fact_json = _fact_json(fact_pack)
        # Delega al motore CONDIVISO (ai/llm.py — stessa invocazione headless); le eccezioni risalgono al fail-soft di run.py.
        return MotoreClaudeCodeTesto().genera(sistema, fact_json)

    @staticmethod
    def _prompt_di_sistema() -> str:
        """System prompt = sezione «Prompt di sistema» del file dell'analista.

        Si prende il testo tra i marcatori: la nota in testa e la sezione «Input»
        (descrive lo stdin: il fact-pack arriva come messaggio utente, non
        incollato nel prompt) restano fuori. In coda il rinforzo anti-deriva.
        """
        lang = settings.get("APP_LANGUAGE")
        percorso = _prompt_path(lang)
        template = percorso.read_text(encoding="utf-8")
        inizio = template.find(_MARK_INIZIO)
        fine = template.find(_MARK_FINE)
        if inizio == -1 or fine == -1 or fine <= inizio:
            raise RuntimeError(
                f"markers '{_MARK_INIZIO}' / '{_MARK_FINE}' not found in "
                f"{percorso.name}: the system prompt cannot be built."
            )
        return template[inizio + len(_MARK_INIZIO):fine].strip() + _rinforzo_finale(lang)


class MotoreTestoPerReport:
    """Adatta un motore testuale condiviso (ai.llm) all'interfaccia del report:
    stesso prompt di sistema e stesso fact-pack serializzato del motore Claude Code."""

    def __init__(self, motore: MotoreTesto) -> None:
        self._motore = motore

    def commenta(self, fact_pack: dict) -> str:
        sistema = MotoreClaudeCode._prompt_di_sistema()
        fact_json = _fact_json(fact_pack)
        return self._motore.genera(sistema, fact_json)


def crea_motore() -> MotoreLLM | None:
    """Factory del report: delega a `ai.llm.crea_motore_testo()` (unica fonte di
    verità del provider: AI_LLM_PROVIDER, con fallback su REPORT_LLM_PROVIDER).

    None = nessun motore: il chiamante degrada in fail-soft (email senza
    commento AI). Provider non implementato → NotImplementedError; valore
    sconosciuto → ValueError (fallire forte, non in silenzio).
    """
    motore = crea_motore_testo()
    if motore is None:
        return None
    if isinstance(motore, MotoreTestoMock):
        return MotoreMock()  # mock del report: testo costruito dal fact-pack
    if isinstance(motore, MotoreClaudeCodeTesto):
        return MotoreClaudeCode()
    return MotoreTestoPerReport(motore)
