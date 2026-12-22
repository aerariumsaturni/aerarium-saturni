# Osservazioni AI sui movimenti bancari (v1 STANDALONE).
#
# Questo modulo AFFIANCA (non sostituisce) le 5 regole DETERMINISTICHE del
# fact-pack (analytics/monthly_report.py: categoria_outlier, duplicato,
# fee_nuova, merchant_nuovo, dati_stantii) e NON tocca il report mensile: l'email
# contiene SOLO le anomalie a regole; mettere queste osservazioni AI nell'email
# resta una decisione futura.
#
# Cosa fa: manda all'LLM i movimenti bancari del mese + aggregati di contesto
# dei 3 mesi precedenti e chiede pattern VISIBILI nei dati (abbonamenti
# ricorrenti, spese fuori scala rispetto al contesto, fee/commissioni).
# La risposta e' validata rigidamente: tipo/severita fuori dominio o ids non
# appartenenti ai movimenti del mese -> voce SCARTATA con warning (mai fidarsi
# ciecamente dell'output del modello).
#
# Privacy — dati verso l'LLM: SOLO id riga, data, importo EUR, controparte,
# descrizione e categoria. MAI numeri di conto/IBAN, nomi dei conti, raw_ref
# o nomi delle fonti. Perimetro: soli movimenti bancari (source enablebanking),
# lo stesso su cui girano le regole deterministiche.
#
# READ-ONLY: solo SELECT sul DB, la connessione CLI e' aperta read_only come
# report/run.py. Motore LLM: ai/llm.py (MAI un provider inline qui).
#
# CLI:
#     python -m ai.anomalie [--mese AAAA-MM] [--json]
#     # default: il mese solare precedente alla data odierna
# Exit code (visibili al Task Scheduler di Windows, come gli altri job):
#     0 = osservazioni stampate (ZERO osservazioni e' un esito valido)
#     2 = input/configurazione non validi (mese malformato, motore assente
#         o sconosciuto, variabili POSTGRES_* mancanti)
#     3 = errore DB
#     4 = errore motore (CLI claude fallita, risposta non JSON / non array)

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Any

from ai.llm import MotoreTesto, crea_motore_testo, genera_json
from analytics.bank_movements import (
    B_INTERNAL,
    B_INVESTED,
    classify_bank_movement,
)
from analytics.monthly_report import (
    _BANK_SQL_A,
    _MESE_RE,
    _bounds,
    _f,
    _load_dotenv,
    _mese_precedente,
    _mesi_indietro,
    _pg_conninfo,
    _to_date,
    _ym,
)
from core import clock

log = logging.getLogger(__name__)

# Mesi di contesto PRIMA del mese osservato (aggregati per controparte).
MESI_CONTESTO = 3

# Domini ammessi nell'output del modello: tutto il resto viene scartato.
TIPI_VALIDI = frozenset({"abbonamento", "fuori-scala", "commissione", "altro"})
SEVERITA_VALIDE = frozenset({"bassa", "media", "alta"})

# Prompt di sistema: il modello e' un revisore, NON un consulente. Vincola
# l'output all'array JSON e vieta numeri inventati e consigli d'investimento.
PROMPT_SISTEMA = (
    "Sei un revisore dei movimenti bancari personali di un privato. Ricevi un "
    "JSON con i movimenti di un mese (movimenti_mese) e aggregati di contesto "
    "dei 3 mesi precedenti per controparte (contesto_3_mesi_precedenti). "
    "Importi in EUR: negativi = uscite, positivi = entrate.\n"
    "Segnala SOLO pattern VISIBILI nei dati forniti:\n"
    "- possibili abbonamenti/addebiti ricorrenti (stessa controparte, importo "
    "simile, cadenza circa mensile nel contesto);\n"
    "- spese fuori scala rispetto al contesto fornito;\n"
    "- fee/commissioni.\n"
    "VIETATO inventare numeri non presenti nei dati. VIETATO dare consigli di "
    "investimento o giudizi sulle scelte finanziarie.\n"
    "Rispondi con SOLO un array JSON, senza testo prima o dopo, nel formato:\n"
    '[{"tipo": "abbonamento|fuori-scala|commissione|altro", '
    '"descrizione": "<1-2 frasi in italiano coi numeri PRESI DAI DATI>", '
    '"severita": "bassa|media|alta", '
    '"ids": [<id interi dei movimenti del mese coinvolti>]}]\n'
    "Se non osservi nulla di rilevante rispondi esattamente: []"
)


# ---------------------------------------------------------------------------
# Caricamento dati (solo SELECT — il modulo non scrive MAI)
# ---------------------------------------------------------------------------

def carica_movimenti(
    conn: Any, mese: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Movimenti bancari del mese 'AAAA-MM' + contesto dei 3 mesi precedenti.

    Ritorna (movimenti, contesto):
    - movimenti: righe del mese ordinate per (data, id) con i SOLI campi
      ammessi dalla regola di privacy: id, data, eur, controparte, descrizione,
      categoria. Righe senza controvalore EUR escluse e conteggiate.
    - contesto: {"mesi": [i 3 mesi precedenti], "per_controparte": aggregati
      (movimenti totali, mesi in cui compare, totale mensile medio EUR sui
      mesi presenti), "movimenti_senza_eur_esclusi": n}.

    Solleva ValueError se `mese` e' malformato. Read-only (solo SELECT).
    """
    inizio, fine = _bounds(mese)
    mesi_contesto = sorted(_mesi_indietro(mese, MESI_CONTESTO + 1)[1:])
    finestra_contesto = set(mesi_contesto)

    cur = conn.cursor()
    # Query senza placeholder (compatibile Postgres+sqlite, stesso stile di
    # analytics/monthly_report): i filtri fini avvengono in Python.
    cur.execute(
        "SELECT t.id, t.date, t.amount_base, t.counterparty, t.description, "
        "       t.category, t.base_currency "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE {_BANK_SQL_A} "
        "ORDER BY t.date, t.id"
    )

    movimenti: list[dict[str, Any]] = []
    senza_eur = 0
    n_interni = 0
    n_investimenti = 0
    per_cp: dict[str, dict[str, Any]] = {}
    for riga_id, raw_date, amount_base, counterparty, description, category, \
            valuta_base in cur.fetchall():
        giorno = _to_date(raw_date)
        ym = _ym(giorno)
        in_mese = inizio <= giorno <= fine
        if not in_mese and ym not in finestra_contesto:
            continue    # fuori dalla finestra mese + contesto
        # amount_base e' nella valuta base DI RIGA; solo le righe a base
        # EUR sono confrontabili qui, le altre si escludono e si dichiarano
        eur = _f(amount_base) if (valuta_base or "").upper() == "EUR" else None
        if eur is None:
            senza_eur += 1   # niente controvalore EUR: esclusa e dichiarata
            continue
        # Giroconti interni e bonifici al broker NON sono spese/entrate: escluderli
        # PRIMA del prompt evita falsi "abbonamenti ricorrenti" (money box a
        # cadenza settimanale) e falsi "fuori scala" (bonifici PAC). Classificatore
        # CONDIVISO col saving rate, con la data per la regola del perimetro.
        bucket = classify_bank_movement(eur, category, counterparty, description,
                                        tx_date=giorno)
        if bucket == B_INTERNAL:
            n_interni += 1
            continue
        if bucket == B_INVESTED:
            n_investimenti += 1
            continue
        if in_mese:
            movimenti.append({
                "id": int(riga_id),
                "data": giorno.isoformat(),
                "eur": round(eur, 2),
                "controparte": counterparty,
                "descrizione": description,
                "categoria": category,
            })
        else:
            cp = (counterparty or "").strip()
            if not cp:
                continue    # senza controparte non c'e' aggregato sensato
            slot = per_cp.setdefault(
                cp.upper(), {"nome": cp, "n": 0, "per_mese": {}},
            )
            slot["n"] += 1
            slot["per_mese"][ym] = slot["per_mese"].get(ym, 0.0) + eur

    per_controparte = [
        {
            "controparte": slot["nome"],
            "movimenti": slot["n"],
            "mesi_presenti": len(slot["per_mese"]),
            # Media dei totali mensili sui SOLI mesi in cui compare: insieme a
            # mesi_presenti rende visibile la cadenza (abbonamento ~ 3 su 3).
            "totale_mensile_medio_eur": round(
                sum(slot["per_mese"].values()) / len(slot["per_mese"]), 2
            ),
        }
        for slot in per_cp.values()
    ]
    # Le controparti piu' pesanti per prime (ordine deterministico).
    per_controparte.sort(
        key=lambda r: (-abs(r["totale_mensile_medio_eur"]),
                       r["controparte"].upper())
    )

    # Una sola riga di log (non per-riga) coi conteggi e il motivo (anti-rumore).
    if n_interni or n_investimenti:
        log.info(
            "Esclusi dal perimetro anomalie: %d giroconti interni e "
            "%d bonifici verso il broker (non sono spese/entrate).",
            n_interni, n_investimenti,
        )

    contesto = {
        "mesi": mesi_contesto,
        "per_controparte": per_controparte,
        "movimenti_senza_eur_esclusi": senza_eur,
    }
    return movimenti, contesto


# ---------------------------------------------------------------------------
# Osservazioni AI + validazione rigida dell'output
# ---------------------------------------------------------------------------

def osservazioni_ai(
    motore: MotoreTesto,
    movimenti: list[dict[str, Any]],
    contesto: dict[str, Any],
) -> list[dict[str, Any]]:
    """Chiede al motore le osservazioni e le valida contro il dominio.

    Voci con tipo/severita fuori dominio, descrizione vuota o ids non
    appartenenti ai movimenti del mese vengono SCARTATE con warning (il
    modello non e' una fonte fidata). Lista vuota = esito valido.
    Solleva RuntimeError se il motore fallisce o non risponde con un array.
    """
    messaggio = json.dumps(
        {"movimenti_mese": movimenti, "contesto_3_mesi_precedenti": contesto},
        ensure_ascii=False,
    )
    grezzo = genera_json(motore, PROMPT_SISTEMA, messaggio)
    if not isinstance(grezzo, list):
        raise RuntimeError(
            "risposta del motore non e' un array JSON "
            f"(tipo ricevuto: {type(grezzo).__name__})."
        )

    ids_validi = {m["id"] for m in movimenti}
    valide: list[dict[str, Any]] = []
    for indice, voce in enumerate(grezzo):
        motivo = _motivo_scarto(voce, ids_validi)
        if motivo is not None:
            log.warning(
                "Osservazione %d scartata (%s): %.200r", indice, motivo, voce,
            )
            continue
        valide.append({
            "tipo": voce["tipo"],
            "descrizione": voce["descrizione"].strip(),
            "severita": voce["severita"],
            "ids": sorted({int(i) for i in voce["ids"]}),
        })
    return valide


def _motivo_scarto(voce: Any, ids_validi: set[int]) -> str | None:
    """None se la voce e' valida, altrimenti il motivo (per il warning)."""
    if not isinstance(voce, dict):
        return "non e' un oggetto JSON"
    tipo = voce.get("tipo")
    if not isinstance(tipo, str) or tipo not in TIPI_VALIDI:
        return f"tipo fuori dominio: {tipo!r}"
    severita = voce.get("severita")
    if not isinstance(severita, str) or severita not in SEVERITA_VALIDE:
        return f"severita fuori dominio: {severita!r}"
    descrizione = voce.get("descrizione")
    if not isinstance(descrizione, str) or not descrizione.strip():
        return "descrizione assente o vuota"
    ids = voce.get("ids")
    if not isinstance(ids, list):
        return f"ids non e' una lista: {ids!r}"
    for i in ids:
        if isinstance(i, bool) or not isinstance(i, int):
            return f"id non intero: {i!r}"
        if i not in ids_validi:
            return f"id alieno (non tra i movimenti del mese): {i}"
    return None


# ---------------------------------------------------------------------------
# CLI: python -m ai.anomalie [--mese AAAA-MM] [--json]
# ---------------------------------------------------------------------------

def _log_errore(messaggio: str) -> None:
    print(f"[anomalie] ERRORE: {messaggio}", file=sys.stderr, flush=True)


def _apri_connessione():
    """Connessione Postgres READ-ONLY (stesso pattern di report/run.py).
    Credenziali SOLO da variabili d'ambiente / .env git-ignored."""
    import psycopg

    conn = psycopg.connect(**_pg_conninfo())
    conn.read_only = True  # cintura di sicurezza: la sessione non puo' scrivere
    return conn


def _stampa_leggibile(mese: str, osservazioni: list[dict[str, Any]]) -> None:
    if not osservazioni:
        print(f"[anomalie] {mese}: nessuna osservazione AI (esito valido).")
        return
    print(f"[anomalie] {mese}: {len(osservazioni)} osservazioni AI.")
    for n, voce in enumerate(osservazioni, 1):
        ids = ", ".join(str(i) for i in voce["ids"]) or "—"
        print(
            f"  {n}. [{voce['tipo']}][{voce['severita']}] "
            f"{voce['descrizione']} (movimenti: {ids})"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ai.anomalie",
        description=(
            "Osservazioni AI sui movimenti bancari del mese (read-only sul DB). "
            "Affianca le anomalie deterministiche del fact-pack, non le sostituisce."
        ),
    )
    parser.add_argument(
        "--mese",
        help="Mese solare chiuso, formato AAAA-MM (default: il mese precedente).",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Stampa l'array JSON delle osservazioni invece del testo leggibile.",
    )
    args = parser.parse_args(argv)

    mese = args.mese or _mese_precedente(clock.today())
    if not _MESE_RE.match(mese):
        _log_errore(f"--mese non valido: '{mese}' (formato atteso: AAAA-MM).")
        return 2

    _load_dotenv()

    # Motore PRIMA del DB: senza motore le osservazioni AI non esistono
    # (niente fail-soft qui: questo job E' il layer AI).
    try:
        motore = crea_motore_testo()
    except Exception as exc:   # provider sconosciuto / non implementato
        _log_errore(f"configurazione motore: {exc}")
        return 2
    if motore is None:
        _log_errore(
            "nessun motore LLM configurato (AI_LLM_PROVIDER assente/none): "
            "impossibile generare le osservazioni AI."
        )
        return 2

    try:
        with _apri_connessione() as conn:
            movimenti, contesto = carica_movimenti(conn, mese)
    except RuntimeError as exc:   # configurazione (env POSTGRES_* mancanti)
        _log_errore(f"configurazione: {exc}")
        return 2
    except Exception as exc:      # DB giu'/irraggiungibile: fallire pulito
        _log_errore(f"DB: {exc}")
        return 3

    try:
        osservazioni = osservazioni_ai(motore, movimenti, contesto)
    except Exception as exc:      # motore fallito / risposta non valida
        _log_errore(f"motore: {exc}")
        return 4

    if args.json:
        print(json.dumps(osservazioni, ensure_ascii=False, indent=2))
    else:
        _stampa_leggibile(mese, osservazioni)
    return 0


if __name__ == "__main__":
    sys.exit(main())
