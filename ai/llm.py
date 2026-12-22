# Motore testuale CONDIVISO del layer AI — interfaccia astratta.
#
# Un solo punto di verità per parlare con l'LLM: lo usano il riepilogo mensile
# (report/), la categorizzazione (ai/categorize.py), le anomalie (ai/anomalie.py)
# e la chat coi dati (ai/chat.py). Oggi il motore predefinito e' Claude Code
# headless con la subscription (nessun costo API); domani si puo' passare a
# un'altra cloud (OpenAI, Gemini, Claude API) o a un modello locale (Ollama)
# implementando UN nuovo motore qui, senza toccare i consumatori.
#
# Configurazione (niente segreti nel codice, tutto via variabili d'ambiente;
# fallback sulle REPORT_* storiche così il .env esistente continua a valere):
#   AI_LLM_PROVIDER      = none | mock | claude | anthropic-api | ollama
#                          (fallback REPORT_LLM_PROVIDER)
#   ANTHROPIC_API_KEY    = chiave API (segreta; solo per anthropic-api)
#   AI_ANTHROPIC_MODEL   = modello del motore anthropic-api
#   AI_ANTHROPIC_TIMEOUT_S = timeout duro in secondi (anthropic-api)
#   AI_CLAUDE_BIN        = path del binario `claude`        (fallback REPORT_CLAUDE_BIN)
#   AI_CLAUDE_MODEL      = modello PINNATO, mai un alias    (fallback REPORT_CLAUDE_MODEL)
#   AI_CLAUDE_TIMEOUT_S  = timeout duro in secondi          (fallback REPORT_CLAUDE_TIMEOUT_S)

from __future__ import annotations

import http.client
import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
from typing import Protocol, runtime_checkable

from core import settings
from core.redact import redact
from core.settings import Setting

ENV_PROVIDER = "AI_LLM_PROVIDER"
ENV_PROVIDER_FALLBACK = "REPORT_LLM_PROVIDER"

CLAUDE_BIN_DEFAULT = "claude"
# Sonnet pinnato: più che sufficiente per classificare/commentare/spiegare,
# e leggero sui limiti d'uso di un abbonamento.
CLAUDE_MODEL_DEFAULT = "claude-sonnet-4-6"
CLAUDE_TIMEOUT_DEFAULT_S = 180.0

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
# Haiku 5.5 ($0.10/$0.50 per 1M token, prezzi di ottobre 2026): il
# commento mensile, la categorizzazione e le anomalie sono testi brevi, quindi
# il modello più economico basta; chi vuole più qualità imposta
# AI_ANTHROPIC_MODEL (es. claude-sonnet-5-5). Mai alias, mai suffissi di data.
ANTHROPIC_MODEL_DEFAULT = "claude-haiku-5-5"
ANTHROPIC_TIMEOUT_DEFAULT_S = 120
# Il thinking adattivo dei modelli 5.x conta nel tetto: margine ampio.
ANTHROPIC_MAX_TOKENS = 8000

PROVIDERS = ("none", "claude", "anthropic-api", "mock", "ollama")


def _check_provider(value: str) -> None:
    if value.strip().lower() not in PROVIDERS:
        raise ValueError(f"{ENV_PROVIDER} must be one of: {', '.join(PROVIDERS)}")


settings.register(
    Setting(ENV_PROVIDER, "str", "none", group="ai"),
    # The older name of the same setting: still read when the new one is empty.
    Setting(ENV_PROVIDER_FALLBACK, "str", None, group="ai", env_only=True),
    Setting("AI_CLAUDE_BIN", "str", CLAUDE_BIN_DEFAULT, group="ai"),
    Setting("AI_CLAUDE_MODEL", "str", CLAUDE_MODEL_DEFAULT, group="ai"),
    Setting("AI_CLAUDE_TIMEOUT_S", "int", str(int(CLAUDE_TIMEOUT_DEFAULT_S)), group="ai", minimum=1),
    Setting("ANTHROPIC_API_KEY", "str", None, secret=True, group="ai"),
    Setting("AI_ANTHROPIC_MODEL", "str", ANTHROPIC_MODEL_DEFAULT, group="ai"),
    Setting("AI_ANTHROPIC_TIMEOUT_S", "int", str(ANTHROPIC_TIMEOUT_DEFAULT_S), group="ai",
            minimum=1),
)


def _check_timeout_positivo(valore: int) -> None:
    if valore < 1:
        raise ValueError("AI_ANTHROPIC_TIMEOUT_S deve essere almeno 1 (secondi)")


settings.set_validator("AI_ANTHROPIC_TIMEOUT_S", _check_timeout_positivo)
settings.set_validator(ENV_PROVIDER, _check_provider)


def _env(nome: str, fallback: str, default: str) -> str:
    """Prima la variabile AI_*, poi la gemella REPORT_* storica, poi il default."""
    valore = os.getenv(nome) or os.getenv(fallback) or default
    return valore.strip()


@runtime_checkable
class MotoreTesto(Protocol):
    """Interfaccia unica dei motori: (prompt di sistema, messaggio) → testo."""

    def genera(self, sistema: str, messaggio: str) -> str:
        """Restituisce la risposta testuale del modello."""
        ...


class MotoreTestoMock:
    """Motore finto e deterministico per test e dry-run: stesso input →
    stesso output, nessuna rete. Include un'eco misurabile degli input."""

    def genera(self, sistema: str, messaggio: str) -> str:
        return (
            f"[MOCK] sistema={len(sistema)}ch messaggio={len(messaggio)}ch "
            f"inizio-messaggio={messaggio[:60]!r}"
        )


class MotoreClaudeCodeTesto:
    """Motore reale: Claude Code CLI headless (`claude -p`), con un abbonamento Claude.

    Scelte (le stesse del riepilogo mensile):
    - prompt di sistema via `--system-prompt` (il modello È il ruolo chiesto);
    - messaggio su STDIN (payload lunghi: niente limiti argv);
    - `--output-format json` e parsing di `result` (fallire forte su `is_error`);
    - modello PINNATO via env (mai l'alias di default della CLI);
    - NIENTE `--bare`: non legge il token OAuth; quando `--bare` diventerà il
      default di `-p` andrà disattivato esplicitamente qui (sentinella nei test);
    - cwd NEUTRA, mai il repo: dal repo la CLI carica i file di contesto del progetto e risponde da
      «agente di progetto» (preambolo/markdown/domande);
    - timeout duro → RuntimeError: il chiamante decide (fail-soft o fail-loud).
    """

    def genera(self, sistema: str, messaggio: str) -> str:
        bin_claude = _env("AI_CLAUDE_BIN", "REPORT_CLAUDE_BIN", CLAUDE_BIN_DEFAULT)
        model = _env("AI_CLAUDE_MODEL", "REPORT_CLAUDE_MODEL", CLAUDE_MODEL_DEFAULT)
        timeout_s = float(_env(
            "AI_CLAUDE_TIMEOUT_S", "REPORT_CLAUDE_TIMEOUT_S",
            str(CLAUDE_TIMEOUT_DEFAULT_S),
        ))

        try:
            esito = subprocess.run(
                [
                    bin_claude, "-p",
                    "--output-format", "json",
                    "--model", model,
                    "--system-prompt", sistema,
                ],
                input=messaggio,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                cwd=tempfile.gettempdir(),
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"claude -p oltre il timeout di {timeout_s:.0f}s."
            ) from exc
        except OSError as exc:  # binario assente/non eseguibile
            raise RuntimeError(
                f"binario claude non eseguibile ({bin_claude}): {exc}"
            ) from exc

        if esito.returncode != 0:
            stderr = (esito.stderr or "").strip()[:500]
            raise RuntimeError(
                f"claude -p uscito con codice {esito.returncode}: {stderr}"
            )

        try:
            payload = json.loads(esito.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                "output di claude -p non è JSON valido "
                f"(inizio: {esito.stdout[:120]!r})."
            ) from exc

        if payload.get("is_error"):
            raise RuntimeError(
                f"claude -p ha risposto con is_error=true: "
                f"{str(payload.get('result'))[:200]}"
            )

        testo = str(payload.get("result") or "").strip()
        if not testo:
            raise RuntimeError("claude -p ha restituito una risposta vuota.")
        return testo


class MotoreAnthropicApiTesto:
    """Motore reale: Anthropic Messages API via urllib (solo stdlib).

    POST /v1/messages con `x-api-key` e `anthropic-version`; il testo è la
    concatenazione dei blocchi `type == "text"` (i blocchi thinking si
    ignorano). Ogni errore passa da core.redact e non contiene mai la chiave.
    """

    def genera(self, sistema: str, messaggio: str) -> str:
        chiave = settings.get("ANTHROPIC_API_KEY")
        if not chiave:
            raise RuntimeError("ANTHROPIC_API_KEY non impostata.")
        try:
            modello = settings.get("AI_ANTHROPIC_MODEL")
            timeout_s = settings.get("AI_ANTHROPIC_TIMEOUT_S")
        except ValueError as exc:  # intero malformato o < 1
            raise RuntimeError(redact(f"configurazione anthropic-api: {exc}", 300)) from None

        corpo = json.dumps({
            "model": modello,
            "max_tokens": ANTHROPIC_MAX_TOKENS,
            "system": sistema,
            "messages": [{"role": "user", "content": messaggio}],
        }).encode("utf-8")
        richiesta = urllib.request.Request(
            ANTHROPIC_API_URL, data=corpo, method="POST",
            headers={
                "x-api-key": chiave,
                "anthropic-version": ANTHROPIC_VERSION,
                "content-type": "application/json",
            },
        )

        try:
            with urllib.request.urlopen(richiesta, timeout=timeout_s) as risposta:
                grezzo = risposta.read()
        except urllib.error.HTTPError as exc:
            try:
                dettaglio = exc.read().decode("utf-8", "replace")
            except Exception:  # noqa: BLE001 — il corpo d'errore è facoltativo
                dettaglio = ""
            raise RuntimeError(
                redact(f"Anthropic API ha risposto {exc.code}: {dettaglio}", 300)
            ) from None
        except TimeoutError:
            raise RuntimeError(
                f"Anthropic API oltre il timeout di {timeout_s}s."
            ) from None
        except (OSError, http.client.HTTPException) as exc:  # URLError, DNS, IncompleteRead
            raise RuntimeError(
                redact(f"Anthropic API non raggiungibile: {exc}", 300)
            ) from None

        try:
            payload = json.loads(grezzo)
        except ValueError:
            raise RuntimeError(
                "risposta di Anthropic API non è JSON valido."
            ) from None

        blocchi = payload.get("content") if isinstance(payload, dict) else None
        testo = "".join(
            b.get("text", "") for b in (blocchi or [])
            if isinstance(b, dict) and b.get("type") == "text"
        ).strip()
        if not testo:
            raise RuntimeError("Anthropic API ha restituito una risposta vuota.")
        return testo


def crea_motore_testo() -> MotoreTesto | None:
    """Factory: legge AI_LLM_PROVIDER (fallback REPORT_LLM_PROVIDER).

    None = nessun motore (il chiamante degrada come preferisce). Valore
    sconosciuto → ValueError (fallire forte, non in silenzio).
    """
    provider = _env(ENV_PROVIDER, ENV_PROVIDER_FALLBACK, "none").lower()

    if provider in ("", "none"):
        return None
    if provider == "mock":
        return MotoreTestoMock()
    if provider == "claude":
        return MotoreClaudeCodeTesto()
    if provider == "anthropic-api":
        return MotoreAnthropicApiTesto()
    if provider == "ollama":
        raise NotImplementedError(
            "Motore 'ollama' non ancora implementato (alternativa prevista: "
            "si aggiunge QUI senza toccare i consumatori)."
        )
    # nomina la chiave davvero impostata (AI_* ha la precedenza, poi REPORT_*)
    chiave = ENV_PROVIDER
    if not os.getenv(ENV_PROVIDER) and os.getenv(ENV_PROVIDER_FALLBACK):
        chiave = ENV_PROVIDER_FALLBACK
    raise ValueError(
        f"{chiave} sconosciuto: '{provider}' "
        "(valori ammessi: none, mock, claude, anthropic-api, ollama)."
    )


def genera_json(motore: MotoreTesto, sistema: str, messaggio: str):
    """Chiede al motore una risposta JSON e la fa rispettare.

    Tollera SOLO il fence markdown (```json … ```) che alcuni modelli
    aggiungono; qualunque altra deviazione → RuntimeError con l'inizio della
    risposta (diagnosticabile). I consumatori validano poi il CONTENUTO.
    """
    testo = motore.genera(sistema, messaggio).strip()
    if testo.startswith("```"):
        # rimuove la prima riga (```json o ```) e l'eventuale fence di coda
        righe = testo.splitlines()
        righe = righe[1:]
        if righe and righe[-1].strip().startswith("```"):
            righe = righe[:-1]
        testo = "\n".join(righe).strip()
    try:
        return json.loads(testo)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"risposta del motore non è JSON valido (inizio: {testo[:160]!r})."
        ) from exc
