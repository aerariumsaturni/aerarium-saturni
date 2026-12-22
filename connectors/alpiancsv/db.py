"""Scrittura DB del connettore Alpian CSV: conti, movimenti, saldi (idempotente).


Pattern di revolutcsv/buddybankpdf (DIALECT postgres|sqlite, sqlite SOLO nei test,
upsert ON CONFLICT), con due differenze volute:
- i conti si CREANO qui (Alpian non passa da Enable Banking): uno per valuta,
  `accounts(source='alpiancsv', name='alpian-<CCY>', type='bank', institution='Alpian')`.
  Il `name` non contiene IBAN ne' altri dati personali (l'export non li porta);
- fonte che NON dichiara una valuta base: `base_currency = currency`,
  `amount_base = amount`, `fx_rate = 1` (nessuna conversione alla scrittura; il backfill
  BCE tocca solo le righe a base EUR, quindi queste restano come sono).
Nessun cutoff: Alpian non ha una finestra live con cui sovrapporsi; l'idempotenza e'
tutta nel raw_ref (vedi normalize._raw_ref).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Iterable

from .normalize import INSTITUTION, SOURCE, BalanceRow, TransactionRow

DIALECT_POSTGRES = "postgres"
DIALECT_SQLITE = "sqlite"
FX_IDENTITA = Decimal("1")


def _ph(dialect: str) -> str:
    return "%s" if dialect == DIALECT_POSTGRES else "?"


def account_name(currency: str) -> str:
    return f"alpian-{currency}"


def ensure_account(conn, dialect: str, currency: str) -> int:
    """Id del conto Alpian della valuta, creandolo se manca (idempotente)."""
    ph = _ph(dialect)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO accounts (source, name, type, currency, institution) "
        f"VALUES ({ph}, {ph}, 'bank', {ph}, {ph}) "
        "ON CONFLICT (source, name) DO NOTHING",
        (SOURCE, account_name(currency), currency, INSTITUTION),
    )
    cur.execute(
        f"SELECT id FROM accounts WHERE source = {ph} AND name = {ph}",
        (SOURCE, account_name(currency)),
    )
    return int(cur.fetchone()[0])


def count_account_transactions(conn, dialect: str, account_id: int) -> int:
    cur = conn.cursor()
    cur.execute(f"SELECT COUNT(*) FROM transactions WHERE account_id = {_ph(dialect)}",
                (account_id,))
    return int(cur.fetchone()[0])


def upsert_transactions(conn, dialect: str, account_id: int,
                        rows: Iterable[TransactionRow]) -> int:
    """Upsert su transactions (ON CONFLICT raw_ref). Nessun commit qui.

    In conflitto si aggiornano solo i campi della fonte; le colonne di categoria di
    regole/AI/manuale non si toccano mai.
    """
    ph = _ph(dialect)
    cols = ("(account_id, date, amount, currency, amount_base, fx_rate, base_currency, "
            "counterparty, description, category, is_recurring, raw_ref)")
    values = "(" + ", ".join([ph] * 12) + ")"
    e = "EXCLUDED" if dialect == DIALECT_POSTGRES else "excluded"
    sql = (
        f"INSERT INTO transactions {cols} VALUES {values} "
        f"ON CONFLICT (raw_ref) DO UPDATE SET amount = {e}.amount, "
        f"amount_base = {e}.amount_base, fx_rate = {e}.fx_rate, "
        f"base_currency = {e}.base_currency, counterparty = {e}.counterparty, "
        f"description = {e}.description, category = {e}.category"
    )
    cur = conn.cursor()
    n = 0
    for r in rows:
        cur.execute(sql, (
            account_id, r.date.isoformat(), r.amount, r.currency,
            r.amount, FX_IDENTITA, r.currency,
            r.counterparty, r.description, r.category, False, r.raw_ref,
        ))
        n += 1
    return n


def upsert_balance(conn, dialect: str, account_id: int, b: BalanceRow) -> None:
    """Saldo di chiusura alla data dell'ultimo movimento (UNIQUE conto/valuta/data)."""
    ph = _ph(dialect)
    e = "EXCLUDED" if dialect == DIALECT_POSTGRES else "excluded"
    conn.cursor().execute(
        "INSERT INTO balances (account_id, balance, currency, balance_base, fx_rate, "
        f"base_currency, as_of_date) VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph}) "
        "ON CONFLICT (account_id, currency, as_of_date) DO UPDATE SET "
        f"balance = {e}.balance, balance_base = {e}.balance_base, fx_rate = {e}.fx_rate, "
        f"base_currency = {e}.base_currency",
        (account_id, b.balance, b.currency, b.balance, FX_IDENTITA, b.currency,
         b.as_of_date.isoformat()),
    )
