"""Scrittura DB del backfill Revolut CSV — mapping conti, cutoff EB, upsert idempotente.

Pattern IMITATO da connectors/enablebanking/db.py e connectors/ibkr/backfill.py:
- DIALECT postgres|sqlite (sqlite SOLO per i test, stessa logica SQL);
- upsert INSERT ... ON CONFLICT (raw_ref) DO UPDATE (schema db/schema.sql, NON toccato);
- cutoff anti-sovrapposizione, ma PER-VALUTA e calcolato dal DB:
  cutoff = MIN(date) delle transazioni Enable Banking (raw_ref LIKE 'eb:%') dei conti
  Revolut di quella valuta; fallback = MIN globale sulle transazioni EB dei conti
  Revolut. Si importa SOLO date < cutoff -> il pre-finestra è disgiunto per costruzione
  dal blocco EB (zero dedup fuzzy).

NB schema: transactions NON ha una colonna `source` (verificato su db/schema.sql e
db/migrations/): la provenienza è riconoscibile dal prefisso raw_ref 'revcsv:'.
I conti NON si creano: si scrive SOLO su conti Revolut già esistenti (creati da EB).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Iterable, Optional

from .normalize import TransactionRow

DIALECT_POSTGRES = "postgres"
DIALECT_SQLITE = "sqlite"

# migr. 010: ogni riga dichiara la valuta di amount_base/balance_base.
# Questo connettore scrive gli importi «base» in EUR via tassi BCE (comportamento
# invariato): la dichiarazione e' esplicita, mai lasciata a un default del DB.
BASE_CURRENCY = "EUR"

# institution scritta dal connettore EB (INSTITUTION_DEFAULT in enablebanking/normalize)
INSTITUTION_REVOLUT = "Revolut"
# prefisso raw_ref delle transazioni Enable Banking (idempotenza EB)
EB_RAW_REF_PREFIX = "eb:"


def _placeholder(dialect: str) -> str:
    return "%s" if dialect == DIALECT_POSTGRES else "?"


def _num(value: Optional[Decimal]) -> Any:
    # sqlite3 riceve Decimal via adapter (Decimal->str) registrato nei test;
    # psycopg/Postgres accetta Decimal direttamente.
    return value


def _to_date(value: Any) -> Optional[date]:
    """MIN(date) -> date sia su Postgres (date) sia su sqlite (str ISO)."""
    if value is None:
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def resolve_account_id(conn, dialect: str, currency: str) -> Optional[int]:
    """Id del conto Revolut per la valuta; a parità di valuta (caso EUR: 2 conti)
    vince quello con PIU' transazioni EB esistenti (query, niente id hardcodati).

    Ritorna None se la valuta non ha alcun conto Revolut in DB (sezione da saltare).
    """
    ph = _placeholder(dialect)
    cur = conn.cursor()
    cur.execute(
        f"""
        SELECT a.id
        FROM accounts a
        LEFT JOIN transactions t
            ON t.account_id = a.id AND t.raw_ref LIKE {ph}
        WHERE a.institution = {ph} AND a.currency = {ph}
        GROUP BY a.id
        ORDER BY COUNT(t.id) DESC, a.id ASC
        LIMIT 1
        """,
        (EB_RAW_REF_PREFIX + "%", INSTITUTION_REVOLUT, currency),
    )
    row = cur.fetchone()
    return int(row[0]) if row else None


def compute_cutoff(conn, dialect: str, currency: str) -> Optional[date]:
    """Cutoff per-valuta = prima data EB dei conti Revolut di quella valuta.

    Fallback (valuta senza transazioni EB): prima data EB su TUTTI i conti Revolut.
    Ritorna None se non esiste alcuna transazione EB sui conti Revolut: in quel caso
    il chiamante DEVE saltare (senza finestra EB il backfill non ha un confine sicuro).
    """
    ph = _placeholder(dialect)
    cur = conn.cursor()
    base = (
        f"SELECT MIN(t.date) FROM transactions t "
        f"JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.institution = {ph} AND t.raw_ref LIKE {ph}"
    )
    cur.execute(
        base + f" AND a.currency = {ph}",
        (INSTITUTION_REVOLUT, EB_RAW_REF_PREFIX + "%", currency),
    )
    cutoff = _to_date(cur.fetchone()[0])
    if cutoff is not None:
        return cutoff
    cur.execute(base, (INSTITUTION_REVOLUT, EB_RAW_REF_PREFIX + "%"))
    return _to_date(cur.fetchone()[0])


def count_transactions(conn) -> int:
    """Righe totali in transactions (per misurare le NUOVE: after - before)."""
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM transactions")
    return int(cur.fetchone()[0])


def upsert_rows(conn, dialect: str, account_id: int,
                rows: Iterable[TransactionRow]) -> int:
    """Upsert idempotente su transactions (ON CONFLICT raw_ref DO UPDATE).

    Stesse colonne del connettore EB; is_recurring=False; NESSUN commit qui
    (lo decide il chiamante: dry-run non deve toccare il DB).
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
            account_id, r.date.isoformat(), _num(r.amount), r.currency,
            _num(r.amount_base), _num(r.fx_rate), r.counterparty, r.description,
            r.category, False, r.raw_ref, BASE_CURRENCY,
        ))
        n += 1
    return n
