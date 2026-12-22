"""Entrypoint del connettore Enable Banking: fetch -> normalize -> scrittura DB.

Uso (con sessione EB già creata in secrets/eb_session.json, vedi link.py):
    python -m connectors.enablebanking.run [--bank <slug>]

Every bank is recorded in `bank_accesses` before it is called (quota.py). A scheduled run goes on
when that is not possible; a run for one bank, or asked from the settings page, does not.

Flusso (per ogni conto della sessione):
    /accounts/{uid}/details      -> AccountRow (identità stabile = identification_hash)
    /accounts/{uid}/balances     -> BalanceRow (saldo corrente, datato)
    /accounts/{uid}/transactions -> TransactionRow (solo BOOK; segno da indicator;
                                    tutte le pagine via continuation_key)
poi normalize -> scrittura idempotente su Postgres.

Privacy: MAI loggare session_id, uid, token, chiavi o dati personali grezzi.
Errori attesi (sessione scaduta, re-SCA 180gg, rate limit): si logga e si fallisce
in modo PULITO con exit code != 0 (per il Task Scheduler).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

import httpx

from core import clock
from core.joblock import REQUESTED_VAR
from core.jobs import format_partial, format_reasons

from . import banks, quota
from .client import client, error_code
from .config import load_postgres_config
from .db import DIALECT_POSTGRES, ChiaviNonMigrate, write_normalized
from .normalize import (
    ContoNormalizzato,
    NormalizedData,
    aggiungi_conto,
    normalize_conto,
)
from .uscita import uids_attivi

logger = logging.getLogger("connectors.enablebanking")

STATE_FILE = "secrets/eb_session.json"


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        logger.debug("python-dotenv non installato: si usano le env già presenti.")


def _load_session() -> dict:
    """La sessione EB. Solleva se il file è assente o illeggibile."""
    if not os.path.exists(STATE_FILE):
        raise RuntimeError(
            f"sessione EB non trovata ({STATE_FILE}). "
            "Esegui prima il bootstrap di consenso (connectors.enablebanking.link)."
        )
    try:
        with open(STATE_FILE, encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"sessione EB illeggibile ({STATE_FILE}: {type(exc).__name__}).") from None
    if not isinstance(st, dict):
        raise RuntimeError(f"sessione EB illeggibile ({STATE_FILE}).")
    return st


def _load_session_uids(st: Optional[dict] = None) -> list[str]:
    """Legge gli uid dei conti dalla sessione EB. Solleva se assente/vuota."""
    st = _load_session() if st is None else st
    # senza gli uid «in uscita» di un consenso già sostituito (uscita.uids_attivi)
    uids = uids_attivi(st)
    if not uids:
        raise RuntimeError("nessun conto nella sessione EB (account_uids vuoto).")
    return uids


class NothingToDo(Exception):
    """Every bank this run would call is switched off."""


def _select(state: dict, uids: list[str], bank: Optional[str]) -> list[str]:
    """The accounts of this run: only those of `bank` (a slug) if given, without the banks
    switched off. Accounts tied to no bank belong to full runs only."""
    names, slugs, off = banks.bank_of(state), banks.slugs(state), banks.switched_off(state)
    unknown = banks.unknown_off(state)
    if unknown:
        logger.warning("%s: %d entries match no connected bank and are ignored.",
                       banks.BANKS_OFF, unknown)
    if bank is not None and bank not in slugs.values():
        raise RuntimeError(f"no bank '{bank}' in the Enable Banking session.")

    def slug_of(uid: str) -> str:
        return slugs[names[uid]] if uid in names else banks.UNASSIGNED

    wanted = [u for u in uids if bank is None or slug_of(u) == bank]
    chosen = [u for u in wanted if names.get(u) not in off]
    if chosen:
        return chosen
    if wanted or any(slugs[name] == bank for name in off if name):
        raise NothingToDo
    raise RuntimeError(f"no account for the bank '{bank}' in the Enable Banking session.")


class AccessLog:
    """Records the access to a bank before the bank is called. When it cannot: with `required`
    it raises `quota.NotRecorded`; otherwise one warning per run, and the run goes on."""

    def __init__(self, required: bool):
        self.required = required
        self.warned = False

    def __call__(self, bank: str, kind: str) -> None:
        try:
            with contextlib.closing(quota.connect()) as conn:
                quota.record(conn, bank, kind, datetime.now(timezone.utc))
        except Exception as exc:  # noqa: BLE001 - no database, or migration 016 missing
            if self.required:
                raise quota.NotRecorded(
                    f"the access to the bank '{bank}' could not be recorded "
                    f"({type(exc).__name__}): bank not called.") from None
            if not self.warned:
                self.warned = True
                logger.warning("Bank accesses not recorded (%s): the scheduled run goes on. If the "
                               "database is up, apply its migrations.", type(exc).__name__)


class FetchError(RuntimeError):
    """Errore di rete/HTTP verso Enable Banking (fail pulito, non silenzioso).

    `reason` e' l'etichetta breve ("HTTP 400 ASPSP_ERROR") che finisce nella riga
    PROVIDER_PARTIAL: mai uid, IBAN o nomi. `temporary`: ha senso riprovare fra poco.
    """

    def __init__(self, message: str, reason: str = "error", temporary: bool = False):
        super().__init__(message)
        self.reason = reason
        self.temporary = temporary


# Errors on the bank's side that usually pass by themselves. The Enable Banking FAQ
# (https://enablebanking.com/docs/faq/, read 2026-12-22) says to retry ASPSP_ERROR, the first
# time after 1 minute. ASPSP_RATE_LIMIT_EXCEEDED is not here: it is the daily quota, and the
# same FAQ says to wait 6 hours.
TEMPORARY_ERRORS = {"ASPSP_ERROR", "ASPSP_TIMEOUT"}
RETRY_WAIT_SECONDS = 60
NO_ANSWER = "no answer"      # timeout or broken connection


# Finestra storico transazioni. PSD2 limita l'accesso NON presidiato alle transazioni
# agli ultimi 90 giorni; alcuni ASPSP (Buddy Bank / UniCredit) applicano il limite in
# modo STRETTO e rifiutano con HTTP 422 ("WRONG_TRANSACTIONS_PERIOD", "time period out
# of bound") qualunque richiesta il cui periodo sfori i 90 giorni. Revolut tollera
# l'assenza di date_from, Buddy Bank no. Soluzione conforme allo standard (non un hack
# per-banca): chiedere SEMPRE a tutti gli ASPSP una finestra esplicita <= 90 giorni.
# date_from=oggi-89gg -> HTTP 200; oggi-90gg -> 422.
# Default 89 (massimo sicuro, 1g di margine sotto il bound); override via env per il
# tuning futuro senza toccare il codice. Le righe più vecchie già in DB restano
# (scrittura idempotente, mai DELETE) -> nessuna perdita di storico pregresso.
_DEFAULT_TX_HISTORY_DAYS = 89


def _tx_history_days() -> int:
    """Giorni di storico transazioni da richiedere (<=90). Override: env
    ENABLEBANKING_TX_HISTORY_DAYS. Valore non valido o >89 -> default sicuro 89."""
    raw = os.environ.get("ENABLEBANKING_TX_HISTORY_DAYS", "").strip()
    try:
        days = int(raw)
    except (TypeError, ValueError):
        return _DEFAULT_TX_HISTORY_DAYS
    if days < 1 or days > _DEFAULT_TX_HISTORY_DAYS:
        return _DEFAULT_TX_HISTORY_DAYS
    return days


def _transactions_params(today: date) -> dict:
    """Parametri del fetch transazioni: date_from = oggi - finestra (<=90gg, PSD2).

    Evita l'HTTP 422 'WRONG_TRANSACTIONS_PERIOD' degli ASPSP che applicano stretto il
    limite. date_to omesso di proposito: EB usa "ora" come default.
    """
    date_from = (today - timedelta(days=_tx_history_days())).isoformat()
    return {"date_from": date_from}


def _get_json(c, path: str, what: str, params: dict | None = None) -> dict:
    """GET autenticato che ritorna JSON; alza FetchError su status != 200.

    Privacy: l'eventuale corpo d'errore può contenere dettagli; NON si logga il path
    completo (contiene l'uid del conto). Si logga solo `what` e lo status.
    """
    try:
        r = c.get(path, params=params)
    except httpx.HTTPError:
        # `from None`: the exception's text can hold the address, with the account id in it
        raise FetchError(f"{what}: {NO_ANSWER}", reason=NO_ANSWER, temporary=True) from None
    if r.status_code != 200:
        # tronchiamo e NON includiamo il path (uid) nel messaggio loggato
        code = error_code(r)
        reason = f"HTTP {r.status_code} {code}".rstrip()
        raise FetchError(f"{what}: {reason}", reason=reason, temporary=code in TEMPORARY_ERRORS)
    try:
        return r.json()
    except ValueError as exc:
        raise FetchError(f"{what}: risposta non-JSON", reason="non-JSON response") from exc


# Paginazione (doc EB, GET /accounts/{account_id}/transactions, letta 2026-12-19): la
# risposta porta `continuation_key` finché ci sono altre pagine (null all'ultima); si
# ripassa come query param. Si rimanda anche date_from, per tenere la stessa finestra.
# Tetto alle pagine: ogni pagina è un accesso in più alla banca (quota PSD2).
MAX_PAGINE_TRANSAZIONI = 20


def _fetch_transactions(c, uid: str, today: date) -> dict:
    """Tutte le pagine delle transazioni di un conto, come un unico {'transactions': [...]}.

    Qualunque pagina che fallisce, una chiave ripetuta o più di MAX_PAGINE_TRANSAZIONI pagine
    -> FetchError con il suo `reason` (finisce nella riga PROVIDER_PARTIAL): il conto si salta
    per intero, mai scritto a metà. Meglio un conto fermo di un conto con dati troncati.
    """
    base = _transactions_params(today)
    params = dict(base)
    righe: list = []
    viste: set[str] = set()
    for _ in range(MAX_PAGINE_TRANSAZIONI):
        page = _get_json(c, f"/accounts/{uid}/transactions", "transactions", params=params)
        righe.extend(page.get("transactions") or [])
        chiave = page.get("continuation_key")
        if not chiave:
            return {"transactions": righe}
        if chiave in viste:
            raise FetchError("transactions: continuation_key ripetuta",
                             reason="repeated continuation_key")
        viste.add(chiave)
        params = {**base, "continuation_key": chiave}
    raise FetchError(f"transactions: oltre {MAX_PAGINE_TRANSAZIONI} pagine",
                     reason="too many pages")


def _fetch_one_account(c, uid: str, idx: int,
                       bank: Optional[str] = None) -> Optional[ContoNormalizzato]:
    """Fetch details+balances+transactions di UN conto, normalizzati (`normalize_conto`).

    Ritorna il conto normalizzato (scomposto per valuta se multivaluta),
    oppure None se manca l'identità stabile. Propaga FetchError: la decisione
    skip-o-aborta è del chiamante (`_fetch_accounts`), che la gestisce con l'isolamento
    per-conto.
    """
    details = _get_json(c, f"/accounts/{uid}/details", "details")
    if not (details.get("identification_hash") or "").strip():
        logger.warning("Conto %d: identification_hash assente, saltato.", idx)
        return None
    bal_payload = _get_json(c, f"/accounts/{uid}/balances", "balances")
    tx_payload = _fetch_transactions(c, uid, clock.today())
    # oggi = data del fetch: alcune banche (Buddy Bank, PayPal) danno saldi XPCD senza
    # data; per un saldo "corrente" la data del fetch è il default onesto.
    return normalize_conto(details, bal_payload, tx_payload, clock.today(), institution=bank)


# Records an access to a bank (None = the accounts tied to no bank) with its kind.
Record = Callable[[Optional[str], str], None]


def _fetch_accounts(c, uids: list[str], names: Optional[dict[str, str]] = None,
                    record: Optional[Record] = None, kind: str = "ingest") -> NormalizedData:
    """Itera i conti con ISOLAMENTO PER-CONTO.

    Un FetchError su un conto (es. Buddy Bank flaky: 429 RateLimit o 400 ASPSP_ERROR)
    NON aborte l'intero run: si salta quel conto (i suoi dati restano dall'ultimo run
    buono — scrittura idempotente, mai DELETE) e si prosegue con gli altri. Ogni conto
    è scritto solo se TUTTI e tre i suoi fetch riescono (atomicità per-conto: niente
    conti a metà). Così un hiccup transitorio di un ASPSP non perde gli aggiornamenti
    degli altri.

    I conti falliti per un errore temporaneo della banca si riprovano UNA volta, dopo gli
    altri e dopo RETRY_WAIT_SECONDS: un solo tentativo in più, per restare nella quota PSD2.

    `names`: account id -> bank name. `record` is called once per bank and round, before the
    bank's first call; the first round has the given `kind`, the second one is a `retry`.
    """
    data = NormalizedData(fetch_date=clock.today(), accounts_total=len(uids))
    names = names or {}
    first = [(idx, uid, "") for idx, uid in enumerate(uids, start=1)]
    retry = _fetch_round(c, first, len(uids), data, names, record, kind, last=False)
    if retry:
        logger.info("%d conti con un errore temporaneo della banca: nuovo tentativo fra %d secondi.",
                    len(retry), RETRY_WAIT_SECONDS)
        time.sleep(RETRY_WAIT_SECONDS)
        _fetch_round(c, retry, len(uids), data, names, record, "retry", last=True)
    return data


def _fetch_round(c, accounts: list[tuple[int, str, str]], total: int, data: NormalizedData,
                 names: dict[str, str], record: Optional[Record], kind: str,
                 last: bool) -> list[tuple[int, str, str]]:
    """Un giro sui conti (indice, uid, motivo dell'errore precedente), scritto in `data`.
    Ritorna quelli da riprovare."""
    retry: list[tuple[int, str, str]] = []
    allowed: dict[Optional[str], bool] = {}
    for idx, uid, reason in accounts:
        bank = names.get(uid)
        if bank not in allowed:
            allowed[bank] = True
            if record is not None:
                try:
                    record(bank, kind)
                except quota.NotRecorded as exc:
                    # only this bank is left out: what the others gave is kept
                    logger.error("%s", exc)
                    allowed[bank] = False
        if not allowed[bank]:
            data.skipped_accounts += 1
            data.skipped_reasons.append(reason or "access not recorded")
            continue
        # Privacy: si logga l'indice progressivo, MAI l'uid del conto
        logger.info("Conto %d/%d: details + balances + transactions...", idx, total)
        try:
            conto = _fetch_one_account(c, uid, idx, bank)
        except FetchError as exc:
            if exc.temporary and not last:
                logger.warning("Conto %d: errore temporaneo della banca (%s).", idx, exc)
                retry.append((idx, uid, exc.reason))
                continue
            logger.warning(
                "Conto %d SALTATO per errore fetch (%s). Si prosegue con gli altri; "
                "i suoi dati restano dall'ultimo run.", idx, exc,
            )
            data.skipped_accounts += 1
            data.skipped_reasons.append(exc.reason)
            continue
        if conto is None:
            continue
        aggiungi_conto(data, conto)
        logger.info(
            "Conto %d: %d transazioni BOOK, %d pending saltate, %d invalide%s.",
            idx, len(conto.transactions), conto.n_pending, conto.n_invalid,
            f" (multivaluta: {len(conto.accounts)} sottoconti)" if conto.multivaluta else "",
        )
    return retry


def fetch_and_normalize(bank: Optional[str] = None) -> NormalizedData:
    """Scarica details/balances/transactions per ogni conto e normalizza. With `bank` (a slug)
    only that bank. Raises `NothingToDo` when every bank it would call is switched off."""
    state = _load_session()
    uids = _select(state, _load_session_uids(state), bank)
    logger.info("Sessione EB: %d conti da importare.", len(uids))
    slugs = banks.slugs(state)
    log_access = AccessLog(required=bank is not None or os.environ.get(REQUESTED_VAR) == "1")

    def record(name: Optional[str], kind: str) -> None:
        log_access(slugs[name] if name else banks.UNASSIGNED, kind)

    with client() as c:
        return _fetch_accounts(c, uids, banks.bank_of(state), record,
                               "ingest" if bank is None else "manual")


def main(argv=()) -> int:
    parser = argparse.ArgumentParser(prog="python -m connectors.enablebanking.run")
    parser.add_argument("--bank", metavar="SLUG", help="update only this bank")
    args = parser.parse_args(list(argv))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # Privacy: httpx/httpcore loggano l'URL (contiene l'uid del conto) a INFO: silenziati.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    _load_dotenv()

    try:
        pg_cfg = load_postgres_config()
    except RuntimeError as exc:
        logger.error("Config Postgres mancante: %s", exc)
        return 2

    # --- fetch + normalize (rete reale: sessione EB valida richiesta) ---
    # Nota: gli errori HTTP per-conto sono isolati dentro _fetch_accounts (skip+continua);
    # qui si propaga solo l'errore "duro" di sessione assente/vuota (_load_session_uids).
    try:
        data = fetch_and_normalize(args.bank)
    except NothingToDo:
        logger.info("Banche spente (%s): niente da aggiornare.", banks.BANKS_OFF)
        return 0
    except RuntimeError as exc:
        logger.error("Fetch Enable Banking fallito: %s", exc)
        return 3

    logger.info(
        "Normalizzate: %d conti, %d saldi, %d transazioni "
        "(%d pending saltate, %d invalide, %d conti saltati).",
        len(data.accounts), len(data.balances), len(data.transactions),
        data.skipped_pending, data.skipped_invalid, data.skipped_accounts,
    )

    # Fallimento TOTALE: nessun conto ingerito (tutti saltati per errore o sessione
    # senza conti validi) -> niente da scrivere, fail pulito per lo scheduler.
    if not data.accounts:
        logger.error(
            "Nessun conto ingerito (%d saltati per errore fetch). Run fallito. %s",
            data.skipped_accounts, format_reasons(data.skipped_reasons),
        )
        return 3

    # Successo PARZIALE: qualche conto è stato saltato ma altri sono riusciti. Si
    # scrive ciò che è riuscito ed exit 0 (un hiccup transitorio di un ASPSP non deve
    # marcare l'intero job come fallito ogni volta). Il WARNING resta tracciabile.
    if data.skipped_accounts:
        logger.warning(
            "SUCCESSO PARZIALE: %d conti saltati per errore ASPSP/rete, %d riusciti e "
            "scritti. I conti saltati conservano i dati dell'ultimo run (idempotente).",
            data.skipped_accounts, len(data.accounts),
        )

    # --- scrittura idempotente su Postgres ---
    try:
        import psycopg

        with psycopg.connect(pg_cfg.dsn()) as conn:
            counts = write_normalized(conn, data, dialect=DIALECT_POSTGRES)
    except ChiaviNonMigrate as exc:
        # migrazione 013 mancante: l'ingestione la registra `failed` con questa riga, che e'
        # la causa e il rimedio (nessuna riga scritta: la transazione viene annullata)
        logger.error("Migrazione 013 mancante (chiavi dei movimenti EB), nessuna riga scritta: %s",
                     exc)
        return 4
    except Exception as exc:  # connessione/SQL: fail pulito, non silenzioso
        logger.error("Scrittura su Postgres fallita: %s", exc)
        return 4

    logger.info(
        "Scrittura idempotente OK: accounts=%(accounts)d balances=%(balances)d "
        "transactions=%(transactions)d anticamera_paypal=%(anticamera)d",
        counts,
    )
    # Il job resta verde (exit 0), ma il risultato parziale non deve restare invisibile:
    # una riga strutturata su stderr, che l'ingestione registra come `partial`.
    if data.skipped_accounts:
        print(format_partial(data.skipped_accounts, data.accounts_total, data.skipped_reasons),
              file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
