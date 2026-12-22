"""Scrittura DB del backfill Buddybank PDF — conto, cutoff EB, upsert idempotente.

Pattern IMITATO da connectors/revolutcsv/db.py (che a sua volta imita enablebanking
e ibkr): DIALECT postgres|sqlite (sqlite SOLO per i test), upsert
INSERT ... ON CONFLICT (raw_ref) DO UPDATE su db/schema.sql (NON toccato).

Differenze deliberate rispetto a revolutcsv:
- il conto è UNO SOLO (institution='Buddy Bank'): 0 o >1 conti = errore, non skip
  (fail loud, mai indovinare il conto del patrimonio);
- cutoff = MIN(date) delle transazioni ENABLE BANKING del conto (raw_ref LIKE
  'eb:%'), NON di tutte le tx: dopo il 1° backfill il conto contiene righe
  'bbpdf:' vecchie, e un cutoff su tutte le tx si auto-abbasserebbe, bloccando
  un secondo export su un periodo successivo. Stesso modello di revolutcsv.

NB schema: transactions NON ha una colonna `source` (come per
revolutcsv): la provenienza è riconoscibile dal prefisso raw_ref 'bbpdf:'.
Il conto NON si crea: si scrive SOLO sul conto Buddy Bank già creato da EB.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Iterable, Optional

from .normalize import TransactionRow

DIALECT_POSTGRES = "postgres"
DIALECT_SQLITE = "sqlite"

# migr. 010: ogni riga dichiara la valuta di amount_base/balance_base.
# Questo connettore scrive gli importi «base» in EUR via tassi BCE (comportamento
# invariato): la dichiarazione e' esplicita, mai lasciata a un default del DB.
BASE_CURRENCY = "EUR"

# institution scritta dal connettore EB (BANK_BY_BIC_PREFIX in enablebanking)
INSTITUTION_BUDDYBANK = "Buddy Bank"
# prefisso raw_ref delle transazioni Enable Banking (confine della finestra live)
EB_RAW_REF_PREFIX = "eb:"


class AccountResolutionError(Exception):
    """Zero o più di un conto Buddy Bank in DB: non si indovina, ci si ferma."""


class BankMissingError(AccountResolutionError):
    """No Buddy Bank account yet, or none of its movements: the bank must be connected first."""


def _placeholder(dialect: str) -> str:
    return "%s" if dialect == DIALECT_POSTGRES else "?"


def _to_date(value: Any) -> Optional[date]:
    """MIN(date) -> date sia su Postgres (date) sia su sqlite (str ISO)."""
    if value is None:
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def resolve_account_id(conn, dialect: str) -> int:
    """Id dell'UNICO conto Buddy Bank (query su institution, MAI id hardcodato).

    Solleva AccountResolutionError se i conti trovati sono 0 o piu' di 1: il
    backfill scrive sul patrimonio dell'utente, non si tira a indovinare.
    """
    ph = _placeholder(dialect)
    cur = conn.cursor()
    cur.execute(
        f"SELECT id FROM accounts WHERE institution = {ph} ORDER BY id",
        (INSTITUTION_BUDDYBANK,),
    )
    ids = [int(row[0]) for row in cur.fetchall()]
    if not ids:
        raise BankMissingError(f"no account with institution='{INSTITUTION_BUDDYBANK}'")
    if len(ids) != 1:
        raise AccountResolutionError(
            f"Attesi ESATTAMENTE 1 conto con institution="
            f"'{INSTITUTION_BUDDYBANK}', trovati {len(ids)}: {ids}")
    return ids[0]


def compute_cutoff(conn, dialect: str, account_id: int) -> Optional[date]:
    """Cutoff = prima data delle transazioni EB del conto (raw_ref 'eb:%').

    Ritorna None se il conto non ha transazioni EB: senza finestra live non
    esiste un confine sicuro e il chiamante DEVE fermarsi (mai importare tutto).
    """
    ph = _placeholder(dialect)
    cur = conn.cursor()
    cur.execute(
        f"SELECT MIN(date) FROM transactions "
        f"WHERE account_id = {ph} AND raw_ref LIKE {ph}",
        (account_id, EB_RAW_REF_PREFIX + "%"),
    )
    return _to_date(cur.fetchone()[0])


def count_transactions(conn) -> int:
    """Righe totali in transactions (per misurare le NUOVE: after - before)."""
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM transactions")
    return int(cur.fetchone()[0])


def upsert_rows(conn, dialect: str, account_id: int,
                rows: Iterable[TransactionRow]) -> int:
    """Upsert idempotente su transactions (ON CONFLICT raw_ref DO UPDATE).

    Stesse colonne degli altri connettori; is_recurring=False; NESSUN commit qui
    (lo decide il chiamante: il dry-run non deve toccare il DB).
    Ritorna il numero di statement eseguiti (upsertati, non necessariamente nuovi).
    """
    ph = _placeholder(dialect)
    cols = ("(account_id, date, amount, currency, amount_base, fx_rate, "
            "counterparty, description, category, is_recurring, raw_ref, base_currency)")
    values = "(" + ", ".join([ph] * 12) + ")"
    e = "EXCLUDED" if dialect == DIALECT_POSTGRES else "excluded"
    set_clause = (
        f"amount = {e}.amount, currency = {e}.currency, "
        f"amount_base = {e}.amount_base, fx_rate = {e}.fx_rate, "
        f"counterparty = {e}.counterparty, description = {e}.description, "
        f"category = {e}.category"
    )
    sql = (f"INSERT INTO transactions {cols} VALUES {values} "
           f"ON CONFLICT (raw_ref) DO UPDATE SET {set_clause}")
    cur = conn.cursor()
    n = 0
    for r in rows:
        cur.execute(sql, (
            account_id, r.date.isoformat(), r.amount, r.currency,
            r.amount_base, r.fx_rate, r.counterparty, r.description,
            r.category, False, r.raw_ref, BASE_CURRENCY,
        ))
        n += 1
    return n
