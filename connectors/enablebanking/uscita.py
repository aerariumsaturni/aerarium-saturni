"""Lettura degli uid «in uscita» nel file di sessione EB (vedi `consenso._in_uscita_dopo_rinnovo`).

Modulo a parte, senza dipendenze: lo importa anche `run.py`, mentre `consenso` porta con sé
anche il router delle notifiche (per `avvisa`), che all'ingest non serve
(`jobs/tests/test_dockerfile_jobs.py`).
"""

from __future__ import annotations

import datetime as dt
from typing import Any


def parse_data(valore: Any) -> dt.datetime | None:
    if not isinstance(valore, str) or not valore.strip():
        return None
    try:
        d = dt.datetime.fromisoformat(valore.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def uids_scaduti_in_uscita(stato: dict, oggi: dt.datetime, banca: str | None = None) -> set[str]:
    """Leaving ids whose old consent has expired, of `banca` only if given."""
    banche = stato.get("banche") if isinstance(stato.get("banche"), dict) else {}
    scaduti: set[str] = set()
    for nome, rec in banche.items():
        if banca is not None and nome != banca:
            continue
        uscita = rec.get("in_uscita") if isinstance(rec, dict) else None
        if isinstance(uscita, dict):
            fino = parse_data(uscita.get("valid_until"))
            if fino is not None and fino < oggi:
                scaduti.update(u for u in uscita.get("account_uids") or [] if u)
    return scaduti


def uids_attivi(stato: dict) -> list[str]:
    """`account_uids` without the leaving ids: what a run calls.

    A new consent replaces the old one at once, even if the bank would still accept the old ids:
    they point to accounts the new consent already covers, or to accounts that were closed or not
    approved again. Calling them until the old consent expired made every run partial for months."""
    banche = stato.get("banche") if isinstance(stato.get("banche"), dict) else {}
    uscenti: set[str] = set()
    for rec in banche.values():
        uscita = rec.get("in_uscita") if isinstance(rec, dict) else None
        if isinstance(uscita, dict):
            uscenti.update(u for u in uscita.get("account_uids") or [] if u)
    return [u for u in stato.get("account_uids") or [] if isinstance(u, str) and u and u not in uscenti]
