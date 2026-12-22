"""Client Enable Banking: auth JWT RS256 + httpx.

Centralizza il caricamento config (.env) e la firma del JWT richiesto da EB.
La chiave privata NON viene mai stampata o loggata.
"""

from __future__ import annotations

import os
import re
import time

import httpx
import jwt
from dotenv import load_dotenv

API_BASE = "https://api.enablebanking.com"


def load_config() -> tuple[str, str]:
    """Ritorna (app_id, private_key_pem) da .env. Solleva se mancano."""
    load_dotenv()
    app_id = os.environ.get("ENABLEBANKING_APP_ID", "").strip()
    key_path = os.environ.get("ENABLEBANKING_PRIVATE_KEY_PATH", "").strip()
    if not app_id or not key_path:
        raise RuntimeError("ENABLEBANKING_APP_ID o ENABLEBANKING_PRIVATE_KEY_PATH mancanti in .env")
    if not os.path.exists(key_path):
        raise RuntimeError(f"chiave privata non trovata: {key_path}")
    with open(key_path) as fh:
        return app_id, fh.read()


def make_token(app_id: str, private_key_pem: str, ttl: int = 3600) -> str:
    """JWT RS256 con kid=app_id (struttura da docs EB quick-start)."""
    now = int(time.time())
    return jwt.encode(
        {
            "iss": "enablebanking.com",
            "aud": "api.enablebanking.com",
            "iat": now,
            "exp": now + ttl,
        },
        private_key_pem,
        algorithm="RS256",
        headers={"kid": app_id},
    )


def error_code(r) -> str:
    """The `error` code of an Enable Banking error answer ("ASPSP_ERROR"), "" if there is none.
    Only a plain upper-case code is accepted: message and detail may hold personal data."""
    try:
        code = r.json().get("error")
    except (ValueError, AttributeError):
        return ""
    return code if isinstance(code, str) and re.fullmatch(r"[A-Z][A-Z_]{2,48}", code) else ""


def client() -> httpx.Client:
    """httpx.Client con base_url EB e header Authorization già impostato."""
    app_id, key = load_config()
    token = make_token(app_id, key)
    return httpx.Client(
        base_url=API_BASE,
        headers={"Authorization": f"Bearer {token}"},
        timeout=60.0,
    )
