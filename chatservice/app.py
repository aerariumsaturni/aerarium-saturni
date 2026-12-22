# Servizio host della chat web (superficie di AI). Gira FUORI Docker sul
# nodo che ha la CLI Claude + il token (un host Docker o WSL):
# il container api non ha CLI/auth. Bind 127.0.0.1:8100 soltanto.
#
# Responsabilità di questo modulo: confezionare in SSE la pipeline a stadi
# `ai.chat.eventi` (che è la sola verità del motore). Il browser non parla mai
# con questo servizio: solo il proxy Next lo raggiunge (loopback/host-gateway).
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from ai.chat import _apri_connessione, eventi
from ai.llm import crea_motore_testo
from core import overrides

log = logging.getLogger("chatservice")
ROOT = Path(__file__).resolve().parents[1]

app = FastAPI(title="Aerarium Saturni chat service", docs_url=None, redoc_url=None)


class Domanda(BaseModel):
    domanda: str
    override: dict[str, Any] | None = None


# Punti di iniezione (i test li sostituiscono per restare ermetici):
def _crea_motore():
    return crea_motore_testo()


def _apri_conn():
    return _apri_connessione()


def _apply_settings() -> bool:
    """Lay the values saved on the settings page over `.env`, as every job does. The folder is the
    one Compose mounts, beside the code, wherever this service was started from. False when the
    file is there and cannot be read: `.env` alone could switch on again a service that the user
    turned off on the page. No file at all is normal, and `.env` counts."""
    folder = ROOT / overrides.CONFIG_DIR
    try:
        overrides.load(folder)
        overrides.apply(folder)
        return True
    except Exception as exc:  # noqa: BLE001 - whatever it is, what the user chose is not known
        log.error("the settings file cannot be used (%s): the question was refused",
                  type(exc).__name__)
        return False


def _sse(evento: str, payload: dict[str, Any]) -> str:
    """Un frame SSE: `event:` + `data:` (JSON) + riga vuota di chiusura."""
    return f"event: {evento}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.get("/health")
def health() -> dict[str, str]:
    return {"stato": "ok"}


@app.post("/chat")
def chat_endpoint(req: Domanda):
    domanda = (req.domanda or "").strip()
    if not domanda:
        return JSONResponse({"errore": "domanda vuota"}, status_code=400)

    if not _apply_settings():
        return JSONResponse(
            {"codice": "chat_settings_unreadable",
             "errore": "config/settings.json cannot be read by the user that runs the chat "
                       "service, so nothing was sent to the AI. Give that user access to it."},
            status_code=503,
        )
    motore = _crea_motore()
    if motore is None:
        return JSONResponse(
            {"codice": "chat_off", "errore": "AI is off (AI_LLM_PROVIDER is none)."},
            status_code=503,
        )

    def genera():
        conn = None
        try:
            conn = _apri_conn()
            for evento, payload in eventi(
                motore, conn, domanda, override=req.override
            ):
                yield _sse(evento, payload)
        except Exception as exc:  # connect/stream fallito DOPO gli header: errore come dato, non eccezione
            yield _sse("errore", {"tipo": "db", "messaggio": str(exc)})
            yield _sse("fine", {})
        finally:
            if conn is not None:
                conn.close()

    return StreamingResponse(genera(), media_type="text/event-stream")
