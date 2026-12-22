"""Categorizzazione AI delle transazioni bancarie.

Arricchisce transactions.category_ai (migrazione 005) con una categoria di spesa
in italiano scelta da una TASSONOMIA CHIUSA (CATEGORIE_AI). La colonna tecnica
`category` (dalla banca: CARD_PAYMENT, TRANSFER, FEE, ATM...) resta la verità
della fonte e NON viene mai toccata: l'AI aggiunge, non sovrascrive.

Motore LLM: ai/llm.py (condiviso) — questo modulo NON sa quale
provider gira dietro, riceve un MotoreTesto e usa genera_json().

Proprietà ferme:
- Mai spazzatura a DB: la risposta del modello è VALIDATA — categoria fuori
  tassonomia o id sconosciuto -> riga scartata con warning, le altre si salvano.
- Privacy: al modello vanno SOLO id riga, data, importo, controparte,
  descrizione e categoria tecnica (CAMPI_PROMPT). MAI numeri di conto, IBAN,
  raw_ref, account_id.
- Idempotenza: si selezionano solo righe con category_ai IS NULL e l'UPDATE ha
  la guardia `AND category_ai IS NULL` — rieseguire non riscrive né duplica.
- Pre-pass deterministico (REGOLE_PRE_PASS): le categorie tecniche con una
  categoria ovvia (es. EXCHANGE -> Trasferimenti e giroconti) si assegnano
  SENZA motore — stabili tra i run e zero chiamate sprecate.

CLI (credenziali SOLO da variabili d'ambiente / .env git-ignored):
    python -m ai.categorize [--limit N] [--batch N] [--dry-run] [--includi-entrate]

Exit code (visibili al Task Scheduler di Windows, come gli altri job):
    0 = categorizzazione riuscita (o nulla da fare)
    2 = configurazione non valida (motore assente/sconosciuto, env mancanti)
    3 = errore DB / connessione
    4 = errore del motore o risposta inutilizzabile
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from ai.llm import MotoreTesto, crea_motore_testo, genera_json
from analytics.categorie import CATEGORIE, colonne_categoria

# Tassonomia CHIUSA delle categorie di spesa (usata IDENTICA nel prompt).
# UNICA fonte: analytics/categorie.CATEGORIE, qui ri-esportata col nome storico.
# Chi legge (dashboard, report mensile) può contare su questo insieme finito.
CATEGORIE_AI: tuple[str, ...] = CATEGORIE

# Gli UNICI campi che escono verso il modello: niente conti, IBAN, raw_ref.
CAMPI_PROMPT: tuple[str, ...] = (
    "id", "data", "importo", "controparte", "descrizione", "categoria_tecnica",
)

# Regole DETERMINISTICHE applicate PRIMA del motore (pre-pass): categoria
# tecnica -> categoria AI. Un cambio valuta (EXCHANGE) è movimento di denaro,
# non un costo: lasciate al modello, quelle righe si dividono in modo incoerente tra
# «Commissioni bancarie» e «Trasferimenti e giroconti».
# Ogni categoria qui DEVE appartenere a CATEGORIE_AI.
REGOLE_PRE_PASS: dict[str, str] = {
    "EXCHANGE": "Trasferimenti e giroconti",
}

# Dialetto SQL (stesso approccio di connectors/enablebanking/db.py):
# psycopg usa %s e now(), sqlite3 usa ? e CURRENT_TIMESTAMP.
DIALECT_POSTGRES = "postgres"
DIALECT_SQLITE = "sqlite"

LIMIT_DEFAULT = 100
BATCH_DEFAULT = 40

# Prompt di sistema: classificatore rigoroso, tassonomia chiusa, output SOLO
# array JSON. La tassonomia è iniettata IDENTICA da CATEGORIE_AI (unica fonte).
PROMPT_SISTEMA = (
    "Sei un classificatore RIGOROSO di transazioni bancarie personali.\n"
    "Per ogni transazione ricevi: id, data, importo (negativo = uscita), "
    "controparte, descrizione, categoria_tecnica (codice grezzo della banca).\n"
    "Assegna a OGNI transazione esattamente UNA categoria da questa tassonomia "
    "CHIUSA, ricopiata carattere per carattere:\n"
    + "\n".join(f"- {c}" for c in CATEGORIE_AI)
    + "\n\nSe nessuna categoria è chiaramente adatta usa \"Altro\". "
    "Non inventare categorie nuove, non modificare quelle elencate.\n"
    "Rispondi SOLO con un array JSON nel formato "
    '[{"id": <int>, "categoria": "<una voce della tassonomia>"}], '
    "senza testo prima o dopo, senza spiegazioni."
)


def _log(messaggio: str) -> None:
    print(f"[categorize] {messaggio}", flush=True)


def _warn(messaggio: str) -> None:
    print(f"[categorize] WARNING: {messaggio}", file=sys.stderr, flush=True)


def _log_errore(messaggio: str) -> None:
    print(f"[categorize] ERRORE: {messaggio}", file=sys.stderr, flush=True)


# ------------------------------------------------------------------ selezione

def seleziona(conn: Any, limit: int = LIMIT_DEFAULT,
              solo_uscite: bool = True) -> list[dict[str, Any]]:
    """Righe transactions ancora da categorizzare (category_ai IS NULL) e NON coperte
    da una correzione manuale o da una regola (l'AI e' l'ultimo livello).

    Default: solo le USCITE (amount < 0) — le entrate hanno una categoria quasi
    sempre ovvia e si includono a richiesta (--includi-entrate). Più recenti
    prima: sono le più utili nella dashboard. Espone SOLO i CAMPI_PROMPT.

    Importo: amount_base (EUR, comparabile) se presente, altrimenti amount
    nativo — per classificare conta l'ordine di grandezza, non il cambio.
    """
    filtro_uscite = "AND amount < 0" if solo_uscite else ""
    # l'AI lavora SOLO sui movimenti che correzione manuale e regole non coprono
    # (sul DB migrato alla 011; prima della 011 le colonne non esistono e non si filtra).
    presenti = colonne_categoria(conn)
    filtro_coperte = "".join(f"AND {col} IS NULL " for col in ("category_manual", "category_rule")
                             if col in presenti)
    # LIMIT interpolato come intero sanificato: nessun placeholder parametrico,
    # stessa scelta di compatibilità Postgres/sqlite di api/queries.py.
    sql = (
        "SELECT id, date, COALESCE(amount_base, amount), counterparty, "
        "description, category "
        "FROM transactions "
        f"WHERE category_ai IS NULL {filtro_coperte}{filtro_uscite} "
        f"ORDER BY date DESC, id DESC LIMIT {int(limit)}"
    )
    cur = conn.cursor()
    cur.execute(sql)
    righe: list[dict[str, Any]] = []
    for r in cur.fetchall():
        righe.append({
            "id": int(r[0]),
            # sqlite restituisce stringhe ISO, psycopg oggetti date: str() unifica
            "data": str(r[1]),
            "importo": float(r[2]) if r[2] is not None else None,
            "controparte": r[3],
            "descrizione": r[4],
            "categoria_tecnica": r[5],
        })
    return righe


def pre_pass_deterministico(
        righe: list[dict[str, Any]],
) -> tuple[dict[int, str], list[dict[str, Any]]]:
    """Applica REGOLE_PRE_PASS: (mappa id -> categoria, righe residue per l'LLM).

    Le righe con categoria tecnica coperta da una regola NON passano dal
    motore: categoria stabile tra i run, zero chiamate, zero incoerenze.
    """
    mappa: dict[int, str] = {}
    residue: list[dict[str, Any]] = []
    for r in righe:
        categoria = REGOLE_PRE_PASS.get(r["categoria_tecnica"])
        if categoria is None:
            residue.append(r)
        else:
            mappa[r["id"]] = categoria
    return mappa, residue


# ------------------------------------------------------------ categorizzazione

def categorizza_batch(motore: MotoreTesto,
                      righe: list[dict[str, Any]]) -> tuple[dict[int, str], int]:
    """Chiede al motore la categoria di ogni riga e VALIDA la risposta.

    Ritorna (mappa id -> categoria valida, n_voci_scartate). Una voce con
    categoria fuori tassonomia, id sconosciuto o forma inattesa viene SCARTATA
    con warning — mai spazzatura a DB; le voci valide si salvano comunque.
    Solleva RuntimeError se la risposta non è un array JSON (errore di motore).
    """
    if not righe:
        return {}, 0

    messaggio = json.dumps(righe, ensure_ascii=False)
    risposta = genera_json(motore, PROMPT_SISTEMA, messaggio)
    if not isinstance(risposta, list):
        raise RuntimeError(
            "risposta del motore non è un array JSON "
            f"(tipo: {type(risposta).__name__})."
        )

    ids_validi = {r["id"] for r in righe}
    mappa: dict[int, str] = {}
    scartate = 0
    for voce in risposta:
        if not isinstance(voce, dict):
            _warn(f"voce non-oggetto scartata: {str(voce)[:80]!r}")
            scartate += 1
            continue
        id_riga = voce.get("id")
        categoria = voce.get("categoria")
        if not isinstance(id_riga, int) or id_riga not in ids_validi:
            _warn(f"id sconosciuto scartato: {id_riga!r}")
            scartate += 1
            continue
        if categoria not in CATEGORIE_AI:
            _warn(f"categoria fuori tassonomia scartata (id={id_riga}): "
                  f"{str(categoria)[:80]!r}")
            scartate += 1
            continue
        if id_riga in mappa:
            _warn(f"id duplicato nella risposta, tenuta la prima: {id_riga}")
            scartate += 1
            continue
        mappa[id_riga] = categoria
    return mappa, scartate


# ------------------------------------------------------------------ scrittura

def scrivi(conn: Any, mappa: dict[int, str],
           dialect: str = DIALECT_POSTGRES) -> int:
    """UPDATE idempotente: scrive category_ai SOLO dove è ancora NULL.

    La guardia `AND category_ai IS NULL` rende innocuo un secondo run (0 update)
    e protegge eventuali correzioni manuali future. Ritorna le righe aggiornate.
    """
    ph = "%s" if dialect == DIALECT_POSTGRES else "?"
    now_sql = "now()" if dialect == DIALECT_POSTGRES else "CURRENT_TIMESTAMP"
    sql = (
        f"UPDATE transactions SET category_ai = {ph}, category_ai_at = {now_sql} "
        f"WHERE id = {ph} AND category_ai IS NULL"
    )
    cur = conn.cursor()
    aggiornate = 0
    for id_riga, categoria in sorted(mappa.items()):
        cur.execute(sql, (categoria, id_riga))
        aggiornate += cur.rowcount
    conn.commit()
    return aggiornate


# --------------------------------------------------------------- orchestrazione

def esegui(conn: Any, motore: MotoreTesto, *, limit: int = LIMIT_DEFAULT,
           batch: int = BATCH_DEFAULT, dry_run: bool = False,
           solo_uscite: bool = True,
           dialect: str = DIALECT_POSTGRES) -> dict[str, int]:
    """Pipeline completa: seleziona -> categorizza a batch -> scrivi (o stampa).

    Testabile in isolamento (conn sqlite + motore mock): main() aggiunge solo
    env, psycopg e argparse. Ritorna i contatori dell'esecuzione.
    """
    righe = seleziona(conn, limit=limit, solo_uscite=solo_uscite)
    esito = {"selezionate": len(righe), "deterministiche": 0,
             "categorizzate": 0, "scartate": 0, "scritte": 0}
    if not righe:
        _log("nulla da fare: nessuna transazione con category_ai IS NULL.")
        return esito

    # pre-pass deterministico: queste righe non vanno mai al motore
    mappa_totale, righe_llm = pre_pass_deterministico(righe)
    esito["deterministiche"] = len(mappa_totale)
    _log(f"{len(righe)} transazioni da categorizzare "
         f"(pre-pass deterministico: {len(mappa_totale)}, al motore: "
         f"{len(righe_llm)}; batch da {batch}, dry_run={dry_run}).")
    for inizio in range(0, len(righe_llm), max(1, int(batch))):
        gruppo = righe_llm[inizio:inizio + max(1, int(batch))]
        mappa, scartate = categorizza_batch(motore, gruppo)
        esito["categorizzate"] += len(mappa)
        esito["scartate"] += scartate
        _log(f"batch {inizio // max(1, int(batch)) + 1}: "
             f"{len(mappa)} categorizzate, {scartate} scartate.")
        mappa_totale.update(mappa)

    if dry_run:
        # ispezione senza effetti: la mappa si stampa, il DB non si tocca
        print(json.dumps(mappa_totale, ensure_ascii=False, indent=2, sort_keys=True))
        _log(f"dry-run: {len(mappa_totale)} categorie proposte, nessuna scrittura.")
        return esito

    esito["scritte"] = scrivi(conn, mappa_totale, dialect=dialect)
    _log(f"scritte {esito['scritte']} righe su {len(mappa_totale)} categorizzate.")
    return esito


# ------------------------------------------------------------------------ CLI

def _pg_conninfo() -> dict[str, str]:
    """Parametri Postgres dalle variabili d'ambiente (mai nel codice)."""
    import os

    mancanti = [k for k in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")
                if not os.environ.get(k)]
    if mancanti:
        raise RuntimeError(f"Variabili d'ambiente mancanti: {', '.join(mancanti)} "
                           "(vanno definite in .env, mai nel codice).")
    return {
        "host": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        "port": os.environ.get("POSTGRES_PORT", "5432"),
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ["POSTGRES_PASSWORD"],
        "dbname": os.environ["POSTGRES_DB"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ai.categorize",
        description=("Categorizza con l'AI le transazioni bancarie senza "
                     "category_ai (tassonomia chiusa CATEGORIE_AI, migr. 005)."),
    )
    parser.add_argument("--limit", type=int, default=LIMIT_DEFAULT,
                        help=f"massimo di righe per run (default {LIMIT_DEFAULT})")
    parser.add_argument("--batch", type=int, default=BATCH_DEFAULT,
                        help=f"righe per chiamata al motore (default {BATCH_DEFAULT})")
    parser.add_argument("--dry-run", action="store_true",
                        help="stampa la mappa id->categoria SENZA scrivere sul DB")
    parser.add_argument("--includi-entrate", action="store_true",
                        help="categorizza anche le entrate (default: solo uscite)")
    args = parser.parse_args(argv)

    # dotenv + credenziali: stesso pattern del riepilogo mensile (mai nel codice).
    # Niente import di analytics.monthly_report (numpy & co.): il job host
    # gira da una copia minima di ai/ + analytics/categorie.py.
    try:
        from dotenv import load_dotenv

        load_dotenv()   # non sovrascrive le variabili gia' presenti (es. quelle del tunnel)
    except ImportError:
        pass

    try:
        motore = crea_motore_testo()
    except Exception as exc:
        _log_errore(f"motore LLM non configurabile: {exc}")
        return 2
    if motore is None:
        _log_errore("nessun motore LLM configurato (AI_LLM_PROVIDER assente/none): "
                    "la categorizzazione richiede un motore.")
        return 2

    try:
        conninfo = _pg_conninfo()
    except RuntimeError as exc:
        _log_errore(f"config DB: {exc}")
        return 2

    try:
        import psycopg

        conn = psycopg.connect(**conninfo)
    except Exception as exc:
        _log_errore(f"connessione DB fallita: {exc}")
        return 3

    try:
        esegui(conn, motore, limit=args.limit, batch=args.batch,
               dry_run=args.dry_run, solo_uscite=not args.includi_entrate,
               dialect=DIALECT_POSTGRES)
    except RuntimeError as exc:
        # errore del motore o risposta inutilizzabile: fallire forte e visibile
        _log_errore(f"motore: {exc}")
        return 4
    except Exception as exc:
        _log_errore(f"DB: {exc}")
        return 3
    finally:
        conn.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
