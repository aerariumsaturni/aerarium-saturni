"""Verifica copertura ASPSP su Enable Banking.

Interroga GET /aspsps?country=IT firmando un JWT RS256 con la chiave privata
dell'applicazione (registrata nel Control Panel EB). Serve a confermare se
Buddybank (e UniCredit/Revolut) sono nel catalogo connettori EB, prima di
costruire il connettore vero e proprio.

Uso:
    .venv/bin/python -m connectors.enablebanking.check_aspsps [IT]

Config da .env: ENABLEBANKING_APP_ID, ENABLEBANKING_PRIVATE_KEY_PATH.
La chiave privata NON viene mai stampata. JWT struttura verificata sulle docs
EB (enablebanking.com/docs/api/quick-start): header {typ,alg:RS256,kid=app_id},
payload {iss:enablebanking.com, aud:api.enablebanking.com, iat, exp=iat+3600}.
"""

from __future__ import annotations

import os
import sys
import time

import httpx
import jwt
from dotenv import load_dotenv

API_BASE = "https://api.enablebanking.com"
# Banche da cercare nel catalogo (case-insensitive, substring).
TARGET = ("buddybank", "buddy bank", "unicredit", "revolut")


def _build_jwt(app_id: str, private_key_pem: str) -> str:
    now = int(time.time())
    payload = {
        "iss": "enablebanking.com",
        "aud": "api.enablebanking.com",
        "iat": now,
        "exp": now + 3600,
    }
    # kid nell'header = application id (richiesto da EB per identificare la chiave).
    return jwt.encode(
        payload, private_key_pem, algorithm="RS256", headers={"kid": app_id}
    )


def main() -> int:
    load_dotenv()
    country = sys.argv[1] if len(sys.argv) > 1 else "IT"

    app_id = os.environ.get("ENABLEBANKING_APP_ID", "").strip()
    key_path = os.environ.get("ENABLEBANKING_PRIVATE_KEY_PATH", "").strip()
    if not app_id or not key_path:
        print("ERRORE: ENABLEBANKING_APP_ID o ENABLEBANKING_PRIVATE_KEY_PATH mancanti in .env")
        return 2
    if not os.path.exists(key_path):
        print(f"ERRORE: chiave privata non trovata: {key_path}")
        return 2

    with open(key_path) as fh:
        private_key_pem = fh.read()

    token = _build_jwt(app_id, private_key_pem)
    url = f"{API_BASE}/aspsps?country={country}"
    print(f"GET {url}  (app {app_id[:8]}…)")

    try:
        resp = httpx.get(
            url, headers={"Authorization": f"Bearer {token}"}, timeout=30.0
        )
    except httpx.HTTPError as exc:
        print(f"ERRORE rete: {exc}")
        return 1

    print(f"HTTP {resp.status_code}")
    if resp.status_code != 200:
        # NON stampiamo header (potrebbero riflettere il bearer); solo il body diagnostico.
        print(resp.text[:800])
        return 1

    data = resp.json()
    aspsps = data.get("aspsps", data if isinstance(data, list) else [])
    names = sorted({a.get("name", "?") for a in aspsps})
    print(f"\nASPSP per country={country}: {len(aspsps)} totali\n")
    for n in names:
        print(f"  - {n}")

    print("\n=== Banche cercate ===")
    lowered = [(a.get("name", ""), a.get("name", "").lower()) for a in aspsps]
    for needle in TARGET:
        hits = sorted({orig for orig, low in lowered if needle in low})
        mark = "✅" if hits else "❌"
        print(f"  {mark} '{needle}': {hits if hits else 'NON trovata'}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
