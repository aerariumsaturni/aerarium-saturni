# Test dell'avvio del servizio host (bind address, variabile CHAT_BIND_HOST). Su Docker Engine Linux (Raspberry Pi,
# WSL) `host-gateway` risolve all'IP del bridge docker0: un bind solo su
# 127.0.0.1 NON è raggiungibile dal container web. Serve quindi un bind configurabile, con default
# invariato 127.0.0.1 (mai 0.0.0.0 per default).
from __future__ import annotations

import chatservice.__main__ as mainmod


def _cattura_uvicorn(monkeypatch) -> dict:
    chiamata: dict = {}
    monkeypatch.setattr(mainmod.monthly_report, "_load_dotenv", lambda: None)
    monkeypatch.setattr(mainmod.uvicorn, "run", lambda app, **kw: chiamata.update(app=app, **kw))
    return chiamata


def test_bind_default_loopback(monkeypatch):
    monkeypatch.delenv("CHAT_BIND_HOST", raising=False)
    chiamata = _cattura_uvicorn(monkeypatch)
    mainmod.main()
    assert chiamata["app"] == "chatservice.app:app"
    assert chiamata["host"] == "127.0.0.1"
    assert chiamata["port"] == 8100


def test_bind_da_env_per_docker_engine_linux(monkeypatch):
    monkeypatch.setenv("CHAT_BIND_HOST", "172.17.0.1")
    chiamata = _cattura_uvicorn(monkeypatch)
    mainmod.main()
    assert chiamata["host"] == "172.17.0.1"
    assert chiamata["port"] == 8100


def test_bind_env_vuota_resta_loopback(monkeypatch):
    # una riga `CHAT_BIND_HOST=` vuota nel .env non deve aprire su tutte le interfacce
    monkeypatch.setenv("CHAT_BIND_HOST", "  ")
    chiamata = _cattura_uvicorn(monkeypatch)
    mainmod.main()
    assert chiamata["host"] == "127.0.0.1"


def test_env_letta_dopo_il_dotenv(monkeypatch):
    # il valore può stare nel .env: va letto DOPO _load_dotenv, non all'import
    monkeypatch.delenv("CHAT_BIND_HOST", raising=False)
    chiamata: dict = {}
    monkeypatch.setattr(
        mainmod.monthly_report, "_load_dotenv", lambda: monkeypatch.setenv("CHAT_BIND_HOST", "172.17.0.1")
    )
    monkeypatch.setattr(mainmod.uvicorn, "run", lambda app, **kw: chiamata.update(kw))
    mainmod.main()
    assert chiamata["host"] == "172.17.0.1"
