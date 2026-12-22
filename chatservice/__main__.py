# Avvio del servizio host: `.venv/bin/python -m chatservice`.
# Bind di default 127.0.0.1:8100 (mai su internet). Su Docker Engine o WSL2 il
# container web arriva all'host via host-gateway (= IP di docker0, es. 172.17.0.1),
# NON via loopback: lì serve CHAT_BIND_HOST=172.17.0.1 nel .env — il servizio resta
# raggiungibile dai soli container. Carica il .env (credenziali DB + AI_LLM_PROVIDER)
# prima di servire, stesso pattern del comando host report.
#
# ⚠️ Il bind sull'IP del bridge NON basta a tenere fuori la LAN
# — Linux accetta pacchetti per un IP locale da qualunque interfaccia. Va accompagnato
# dal firewall della porta 8100 sull'host (regola che accetta solo i container).
from __future__ import annotations

import os

import uvicorn

from analytics import monthly_report

HOST_DEFAULT = "127.0.0.1"


def main() -> None:
    monthly_report._load_dotenv()
    # letta DOPO il .env; vuota o soli spazi = default loopback (mai 0.0.0.0 per sbaglio)
    host = os.getenv("CHAT_BIND_HOST", "").strip() or HOST_DEFAULT
    uvicorn.run("chatservice.app:app", host=host, port=8100, log_level="info")


if __name__ == "__main__":
    main()
