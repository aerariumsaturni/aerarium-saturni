"""Consenso + fetch dati Enable Banking — bootstrap interattivo.

NB: bootstrap di VERIFICA. L'ingestione "production" verso Postgres
(normalize + upsert idempotente + test) sta in `run.py`, che riusa questo
client. Qui serve solo a provare che i dati di un conto collegato arrivano.

Flusso (una sessione vale fino a ~180gg; dopo, i fetch non richiedono altro SCA):
  1) auth "<ASPSP_NAME>" <COUNTRY> [giorni]
       -> POST /auth, stampa l'URL di consenso. L'utente lo apre, fa la SCA,
          viene rediretto su https://localhost:8443/callback?code=...&state=...
          (pagina rotta = ok), copia il valore di `code` (o tutta la URL).
  2) session "<code-o-url-di-redirect>"
       -> POST /sessions, unisce sessione + conti in secrets/eb_session.json (le altre
          banche restano)
  3) fetch
       -> balances + ultime transactions per ogni conto della sessione

Stato in secrets/eb_session.json (git-ignored).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import sys
import uuid
from pathlib import Path

from core.i18n import t

from . import banks, consenso, consent
from .client import client, error_code
from .uscita import uids_attivi

STATE_FILE = "secrets/eb_session.json"


def _save(data: dict) -> None:
    with consenso.errori_del_file(), consenso.blocca(STATE_FILE):
        consenso.scrivi(STATE_FILE, {**_load(), **data})


def _load() -> dict:
    return consenso._leggi(STATE_FILE)


def _errore(exc: consent.ConsentError) -> int:
    print(t("enablebanking.consenso.error.prefix", error=consent.describe(exc)))
    return 2


def cmd_auth(name: str, country: str, days: int = 90) -> int:
    try:
        started = consent.start(name, country, consent.redirect_url(), str(uuid.uuid4()), days)
        _save({"auth_state": started.state, "aspsp": {"name": name, "country": country},
               "valid_until": started.valid_until})
    except consent.ConsentError as exc:
        return _errore(exc)
    print(f"ASPSP: {name} ({country}) · consenso valido fino a {started.valid_until}\n")
    print("1) Apri questo URL nel browser e completa la SCA:\n")
    print(started.url)
    print("\n2) Dopo il redirect (anche se la pagina e' 'rotta' su localhost:8443),")
    print("   copia il valore di `code` dalla barra indirizzi e lancia:")
    print('   docker compose run --rm cli enablebanking link session "<code-o-url>"')
    return 0


def cmd_session(code_or_url: str) -> int:
    """Completes the consent started by `auth`, with the same merge as `consenso completa`."""
    try:
        aspsp = _load().get("aspsp")
    except consent.ConsentError as exc:
        return _errore(exc)
    if not isinstance(aspsp, dict) or not aspsp.get("name"):
        print(t("enablebanking.link.no_auth"))
        return 2
    try:
        with contextlib.closing(consenso._connect()) as conn:
            done = consent.complete(code_or_url, aspsp["name"], aspsp.get("country") or "IT",
                                    Path(STATE_FILE), conn, dt.datetime.now(dt.timezone.utc))
    except consent.ConsentError as exc:
        return _errore(exc)
    print(f"Conti autorizzati ({done.bank}): {done.accounts}")
    return 0


def cmd_fetch() -> int:
    try:
        st = _load()
    except consent.ConsentError as exc:
        return _errore(exc)
    now = dt.datetime.now(dt.timezone.utc)
    names, off = banks.bank_of(st), banks.switched_off(st)
    uids = [u for u in uids_attivi(st) if names.get(u) not in off]
    if not uids:
        print("Nessun conto in sessione. Esegui prima `auth` e `session`.")
        return 2
    try:
        consenso.registra_accessi(st, uids, now)
    except consent.ConsentError as exc:
        return _errore(exc)
    with client() as c:
        for uid in uids:
            print(f"\n=== Conto {uid} ===")
            rb = c.get(f"/accounts/{uid}/balances")
            print(f"[balances HTTP {rb.status_code}]")
            if rb.status_code == 200:
                for b in rb.json().get("balances", []):
                    amt = b.get("balance_amount", {})
                    print(f"  {b.get('balance_type','?')}: {amt.get('amount','?')} {amt.get('currency','')}")
            else:
                print(f"  {error_code(rb)}")
            rt = c.get(f"/accounts/{uid}/transactions")
            print(f"[transactions HTTP {rt.status_code}]")
            if rt.status_code == 200:
                txs = rt.json().get("transactions", [])
                print(f"  {len(txs)} transazioni; ultime 5:")
                for tx in txs[:5]:
                    amt = tx.get("transaction_amount", {})
                    print(
                        f"   {tx.get('booking_date', tx.get('value_date','?'))} "
                        f"{amt.get('amount','?')} {amt.get('currency','')} "
                        f"{(tx.get('remittance_information') or [''])[0][:50]}"
                    )
            else:
                print(f"  {error_code(rt)}")
    return 0


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]
    if cmd == "auth":
        name = sys.argv[2]
        country = sys.argv[3] if len(sys.argv) > 3 else "IT"
        days = int(sys.argv[4]) if len(sys.argv) > 4 else 90
        return cmd_auth(name, country, days)
    if cmd == "session":
        return cmd_session(sys.argv[2])
    if cmd == "fetch":
        return cmd_fetch()
    print(f"comando sconosciuto: {cmd}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
