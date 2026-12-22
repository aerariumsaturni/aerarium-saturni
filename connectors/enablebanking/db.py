"""Scrittura DB idempotente delle righe normalizzate Enable Banking.

Pattern IMITATO da connectors/ibkr/db.py: stesso approccio DIALECT (postgres|sqlite),
UPSERT (INSERT ... ON CONFLICT DO UPDATE), nessuna dipendenza da un driver specifico.

Idempotenza (db/schema.sql, NON ridisegnato):
- accounts:     UNIQUE(source, name) -> source='enablebanking', name=identification_hash
                (identità STABILE tra sessioni; gli `uid` EB sono effimeri).
- transactions: UNIQUE(raw_ref) -> raw_ref="eb:<hash del conto>:<entry_reference>" (raw_ref_eb).
                Prima della migrazione 013 era "eb:<entry_reference>": lo scrittore rifiuta di
                partire se ne trova ancora (ChiaviNonMigrate), altrimenti duplicherebbe tutto.
- balances:     UNIQUE(account_id, currency, as_of_date).
                EB espone PIÙ balance_type per la stessa (valuta, data); lo schema
                esistente NON ha colonna balance_type nella chiave. Per non collidere
                e non ridisegnare lo schema, si scrive UN SOLO saldo per conto/valuta/data:
                quello "corrente" scelto da preferred_balance() (BALANCE_TYPE_PRIORITY).
                (Non cambia lo schema: e' una scelta di scrittura, annotata per trasparenza.)

NB: la connessione è DB-API 2.0 (psycopg per Postgres nel run reale; sqlite3 nei test).
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any, Iterable

from .closed import closed_accounts
from .normalize import (
    AccountRow,
    BalanceRow,
    INSTITUTION_DEFAULT,
    NormalizedData,
    TransactionRow,
    SOURCE,
    chiave_sottoconto,
    preferred_balance,
    raw_ref_eb,
)

# Conversione FX BCE: per i non-EUR si valorizza
# amount_base/fx_rate dai fx_rates se il tasso esiste. EUR resta a base = amount.
from connectors.ecb import convert as fx_convert


DIALECT_POSTGRES = "postgres"
DIALECT_SQLITE = "sqlite"

# migr. 010: ogni riga dichiara la valuta di amount_base/balance_base.
# Questo connettore scrive gli importi «base» in EUR via tassi BCE (comportamento
# invariato): la dichiarazione e' esplicita, mai lasciata a un default del DB.
BASE_CURRENCY = "EUR"


def _placeholder(dialect: str) -> str:
    return "%s" if dialect == DIALECT_POSTGRES else "?"


def _num(value: Decimal | None) -> Any:
    # sqlite3 riceve Decimal via adapter (Decimal->str) registrato nei test;
    # psycopg/Postgres accetta Decimal direttamente.
    return value


def _ensure_account(cur, dialect: str, account: AccountRow) -> int:
    """Garantisce l'esistenza del conto EB e ne ritorna l'id interno.

    accounts ha UNIQUE(source, name): source='enablebanking',
    name=identification_hash (identità stabile). Idempotente: ON CONFLICT non duplica,
    ma AGGIORNA i campi informativi (currency, institution) all'ultima vista.

    Institution: a name from the session file (`institution_known`) always replaces the stored
    one. A guess only replaces a missing name or INSTITUTION_DEFAULT: an old account id tied to
    no bank, or a fetch without the servicer's BIC, must not rename an account.
    """
    ph = _placeholder(dialect)
    upsert = (
        f"INSERT INTO accounts (source, name, type, currency, institution) "
        f"VALUES ('{SOURCE}', {ph}, 'bank', {ph}, {ph}) "
        "ON CONFLICT (source, name) DO UPDATE SET currency = excluded.currency, "
        f"institution = CASE WHEN {ph} = 1 OR accounts.institution IS NULL "
        f"OR accounts.institution = {ph} THEN excluded.institution ELSE accounts.institution END, "
        "type = excluded.type"
    )
    cur.execute(upsert, (account.identification_hash, account.currency, account.institution,
                         int(account.institution_known), INSTITUTION_DEFAULT))
    cur.execute(f"SELECT id FROM accounts WHERE source = '{SOURCE}' AND name = {ph}",
                (account.identification_hash,))
    return int(cur.fetchone()[0])


def _resolve_balance_base(cur, dialect: str, row: BalanceRow):
    """balance_base/fx_rate per un saldo, dai fx_rates (EUR=1.0; non-EUR via tasso).

    Degradazione pulita: se fx_rates non esiste, ritorna (None, None) senza rompere.
    """
    try:
        rate = fx_convert.lookup_rate(cur, row.currency, row.as_of_date, dialect=dialect)
    except Exception:
        return None, None
    if rate is None:
        return None, None
    eur = fx_convert.to_eur(row.balance, rate)
    return eur, rate


def _upsert_balance(cur, dialect: str, account_pk: int, row: BalanceRow) -> int:
    ph = _placeholder(dialect)
    balance_base, fx_rate = _resolve_balance_base(cur, dialect, row)
    cols = "(account_id, balance, currency, balance_base, fx_rate, as_of_date, base_currency)"
    values = f"({ph}, {ph}, {ph}, {ph}, {ph}, {ph}, {ph})"
    e = "EXCLUDED" if dialect == DIALECT_POSTGRES else "excluded"
    conflict = (
        f"ON CONFLICT (account_id, currency, as_of_date) DO UPDATE SET "
        f"balance = {e}.balance, balance_base = {e}.balance_base, "
        f"fx_rate = {e}.fx_rate"
    )
    sql = f"INSERT INTO balances {cols} VALUES {values} {conflict}"
    cur.execute(sql, (
        account_pk, _num(row.balance), row.currency,
        _num(balance_base), _num(fx_rate), row.as_of_date.isoformat(), BASE_CURRENCY,
    ))
    return 1


class ChiaviNonMigrate(RuntimeError):
    """In DB restano movimenti EB con la chiave vecchia `eb:<entry_reference>`.

    Scrivere ora reinserirebbe come NUOVE tutte le righe degli ultimi 89 giorni (chiave nuova
    `eb:<hash>:<entry_reference>`): si rifiuta e si chiede la migrazione 013.
    """


def _controlla_chiavi(cur, dialect: str, tabella: str, account_pk: int, padre: str) -> None:
    ph = _placeholder(dialect)
    prefisso = raw_ref_eb(padre, "")
    # il pattern LIKE va come parametro: psycopg rifiuta il % letterale nella query
    cur.execute(
        f"SELECT COUNT(*) FROM {tabella} WHERE account_id = {ph} AND raw_ref LIKE {ph} "
        f"AND substr(raw_ref, 1, {ph}) <> {ph}",
        (account_pk, "eb:%", len(prefisso), prefisso),
    )
    n = cur.fetchone()[0]
    if n:
        raise ChiaviNonMigrate(
            f"{tabella}: {n} movimenti EB con la chiave vecchia 'eb:<entry_reference>'. "
            "Applicare db/migrations/013-eb-chiave-per-conto.sql prima di questo codice."
        )


def _upsert_transactions(cur, dialect: str, account_pk: int, rows: Iterable[TransactionRow]) -> int:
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
    conflict = f"ON CONFLICT (raw_ref) DO UPDATE SET {set_clause}"
    sql = f"INSERT INTO transactions {cols} VALUES {values} {conflict}"
    n = 0
    for r in rows:
        amount_base, fx_rate = _resolve_base(cur, dialect, r)
        cur.execute(sql, (
            account_pk, r.date.isoformat(), _num(r.amount), r.currency,
            _num(amount_base), _num(fx_rate), r.counterparty, r.description,
            r.category, False, r.raw_ref, BASE_CURRENCY,
        ))
        n += 1
    return n


def _upsert_anticamera(cur, dialect: str, account_pk: int, r: TransactionRow) -> int:
    """Movimento PayPal -> paypal_movimenti, idempotente su raw_ref.

    Al conflitto si aggiornano SOLO i campi nativi: `stato`, `gemella_tx_id`,
    `promossa_tx_id`, `metodo`, `valutata_il` e la segnalazione sono del passo `paypal` e
    non si toccano mai da qui (una decisione definitiva resta tale).
    """
    ph = _placeholder(dialect)
    e = "EXCLUDED" if dialect == DIALECT_POSTGRES else "excluded"
    cur.execute(
        "INSERT INTO paypal_movimenti (raw_ref, account_id, date, amount, currency, "
        "counterparty, description, bank_transaction_code) "
        f"VALUES ({', '.join([ph] * 8)}) "
        f"ON CONFLICT (raw_ref) DO UPDATE SET account_id = {e}.account_id, date = {e}.date, "
        f"amount = {e}.amount, currency = {e}.currency, counterparty = {e}.counterparty, "
        f"description = {e}.description, bank_transaction_code = {e}.bank_transaction_code",
        (r.raw_ref, account_pk, r.date.isoformat(), _num(r.amount), r.currency,
         r.counterparty, r.description, r.category),
    )
    return 1


def _resolve_base(cur, dialect: str, r: TransactionRow):
    """amount_base/fx_rate per una transazione, valorizzando i non-EUR dai fx_rates.

    - EUR: normalize() ha già messo amount_base=amount, fx_rate=1.0 -> si rispettano.
    - non-EUR: normalize() lascia None; qui si cerca il tasso BCE per (valuta, data)
      col fallback al più recente <= data. Se il tasso esiste -> si valorizza;
      altrimenti restano None (niente più NULL se il tasso c'è, non si inventa).

    Il lookup fx usa la STESSA connessione/dialetto della scrittura EB. Se la tabella
    fx_rates non esiste ancora (es. ambiente senza migrazione 003), si ricade sui
    valori di normalize() senza rompere l'import (degradazione pulita).
    """
    if r.amount_base is not None and r.fx_rate is not None:
        return r.amount_base, r.fx_rate
    try:
        rate = fx_convert.lookup_rate(cur, r.currency, r.date, dialect=dialect)
    except Exception:
        # fx_rates assente o errore di lookup: non si blocca l'import EB
        return r.amount_base, r.fx_rate
    if rate is None:
        return r.amount_base, r.fx_rate
    eur = fx_convert.to_eur(r.amount, rate)
    return eur, rate


def _azzera_valute_scomparse(cur, dialect: str, padre: str, valute: frozenset[str],
                             oggi) -> int:
    """Saldo 0 al giorno del fetch per i sottoconti `<padre>:<VALUTA>` senza saldo nel fetch.

    ASSUNZIONE DA VERIFICARE: una valuta che sparisce dalla risposta
    ha saldo 0. Confronto per prefisso con substr (non LIKE: l'hash potrebbe contenere `_`).
    """
    ph = _placeholder(dialect)
    prefisso = chiave_sottoconto(padre, "")
    cur.execute(
        f"SELECT id, currency FROM accounts WHERE source = '{SOURCE}' "
        f"AND substr(name, 1, {len(prefisso)}) = {ph}",
        (prefisso,),
    )
    n = 0
    for acc_id, valuta in cur.fetchall():
        if (valuta or "").strip().upper() in valute:
            continue
        zero = BalanceRow(account_key="", balance=Decimal("0"), currency=valuta,
                          as_of_date=oggi, balance_type="OTHR")
        n += _upsert_balance(cur, dialect, int(acc_id), zero)
    return n


def write_normalized(conn, data: NormalizedData, *, dialect: str = DIALECT_POSTGRES) -> dict:
    """Scrive accounts/balances/transactions in modo IDEMPOTENTE.

    Args:
        conn: connessione DB-API 2.0 (psycopg per Postgres, sqlite3 per i test).
        data: risultato della normalizzazione EB.
        dialect: 'postgres' (run reale) o 'sqlite' (test di idempotenza).

    Returns:
        Conteggi delle righe processate per tabella.
    """
    cur = conn.cursor()
    counts = {"accounts": 0, "balances": 0, "transactions": 0, "anticamera": 0}

    # risolve l'id interno una sola volta per identification_hash
    account_pks: dict[str, int] = {}
    for acc in data.accounts:
        pk = _ensure_account(cur, dialect, acc)
        account_pks[acc.identification_hash] = pk
        counts["accounts"] += 1

    # balances: un solo saldo "corrente" per conto/valuta/data (vedi nota in alto).
    # Raggruppiamo per (account, valuta, data) e teniamo il balance_type preferito.
    closed = closed_accounts(cur) if data.fetch_date is not None else set()
    back: dict[int, BalanceRow] = {}
    by_account_ccy_date: dict[tuple[str, str, str], list[BalanceRow]] = {}
    for b in data.balances:
        key = (b.account_key, b.currency, b.as_of_date.isoformat())
        by_account_ccy_date.setdefault(key, []).append(b)
    for (account_key, _ccy, _d), rows in by_account_ccy_date.items():
        pk = account_pks.get(account_key)
        if pk is None:
            continue
        chosen = preferred_balance(rows)
        if chosen is not None:
            counts["balances"] += _upsert_balance(cur, dialect, pk, chosen)
            if pk in closed and (pk not in back or chosen.as_of_date > back[pk].as_of_date):
                back[pk] = chosen
    # A closed account the bank gives again. A bank may date a balance by the last movement: the 0
    # written on closing would stay the newest without a row on the day of the fetch.
    for pk, row in back.items():
        if row.as_of_date < data.fetch_date:
            counts["balances"] += _upsert_balance(
                cur, dialect, pk, replace(row, as_of_date=data.fetch_date))

    # conti multivaluta: una valuta che non compare più fra i saldi di un
    # fetch riuscito -> saldo 0 datato al fetch sul suo sottoconto (resta visibile in CASSA)
    for padre, (valute, oggi) in data.multivaluta.items():
        counts["balances"] += _azzera_valute_scomparse(cur, dialect, padre, valute, oggi)

    # chiavi dei movimenti (migr. 013): nessuna riga col formato vecchio sui conti scritti
    padri = {acc.identification_hash: next(
        (p for p in data.multivaluta if acc.identification_hash.startswith(p + ":")),
        acc.identification_hash) for acc in data.accounts}
    for chiave, pk in account_pks.items():
        if data.transactions:
            _controlla_chiavi(cur, dialect, "transactions", pk, padri[chiave])
        if data.anticamera:
            _controlla_chiavi(cur, dialect, "paypal_movimenti", pk, padri[chiave])

    # transactions: idempotenti su raw_ref
    for t in data.transactions:
        pk = account_pks.get(t.account_key)
        if pk is None:
            continue
        counts["transactions"] += _upsert_transactions(cur, dialect, pk, [t])

    # anticamera PayPal: mai in transactions; upsert dei soli campi nativi
    for t in data.anticamera:
        pk = account_pks.get(t.account_key)
        if pk is None:
            continue
        counts["anticamera"] += _upsert_anticamera(cur, dialect, pk, t)

    # ultimo fetch riuscito per conto (migr. 012): solo per un fetch reale (run.py)
    if data.fetch_date is not None:
        ph = _placeholder(dialect)
        for pk in account_pks.values():
            cur.execute(f"UPDATE accounts SET ultimo_fetch = {ph} WHERE id = {ph}",
                        (data.fetch_date.isoformat(), pk))

    conn.commit()
    return counts
