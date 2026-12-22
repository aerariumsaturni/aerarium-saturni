"""Scrittura DB idempotente delle righe normalizzate.

Idempotenza (schema-dati.md + db/schema.sql): rieseguire un import NON duplica.
- positions: chiave unica (account_id, symbol, as_of_date)
- balances:  chiave unica (account_id, currency, as_of_date)
- net_worth_snapshots: chiave unica (snapshot_date, currency_ref) (migr. 010)
Si usa UPSERT (INSERT ... ON CONFLICT DO UPDATE).

«La base della prima scrittura resta»: su una riga già presente le
colonne native e descrittive si aggiornano sempre (una rettifica di IBKR passa),
mentre `*_base` e `fx_rate` si aggiornano SOLO se la base dell'export coincide con
quella della riga (`_se_stessa_base`); `base_currency` non si aggiorna mai. Così un
export in CHF non riscrive le righe nate a base EUR.

Astrazione SQL: questo modulo NON dipende da un driver specifico. Riceve una
connessione DB-API 2.0 (psycopg per Postgres nel run reale; sqlite3 nei test di
idempotenza, dato che senza Docker Postgres non è disponibile sul Mac di sviluppo).
Il dialetto (paramstyle e clausola ON CONFLICT) è selezionabile.

NB: l'integrazione su Postgres REALE resta da provare.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Iterable

from .normalize import (
    BalanceRow,
    CorporateActionRow,
    NetWorthSnapshot,
    NormalizedData,
    PositionRow,
    TradeRow,
    TransactionRow,
)

logger = logging.getLogger("connectors.ibkr.db")


# Dialetti supportati: differiscono per placeholder e sintassi UPSERT.
DIALECT_POSTGRES = "postgres"
DIALECT_SQLITE = "sqlite"


def _placeholder(dialect: str) -> str:
    # psycopg usa %s, sqlite3 usa ?
    return "%s" if dialect == DIALECT_POSTGRES else "?"


def _num(value: Decimal | None) -> Any:
    # sqlite3 non gestisce nativamente Decimal: lo passiamo come str per non perdere
    # precisione; Postgres/psycopg accetta Decimal direttamente.
    return value


def _excluded(dialect: str) -> str:
    return "EXCLUDED" if dialect == DIALECT_POSTGRES else "excluded"


def _se_stessa_base(tabella: str, col: str, dialect: str) -> str:
    """`col = ...` che aggiorna SOLO se la base dell'export è quella della riga.

    altrimenti la colonna resta com'era (la base della prima scrittura
    resta). Sintassi valida sia in Postgres sia in SQLite (riga esistente = nome
    della tabella, riga proposta = EXCLUDED).
    """
    e = _excluded(dialect)
    return (f"{col} = CASE WHEN {tabella}.base_currency = {e}.base_currency "
            f"THEN {e}.{col} ELSE {tabella}.{col} END")


def _ensure_account(cur, dialect: str, account_id: str,
                    base_currency: str | None = None) -> int:
    """Garantisce l'esistenza dell'account IBKR e ne ritorna l'id interno.

    accounts ha UNIQUE(source, name): source='ibkr', name=accountId IBKR.
    Idempotente: ON CONFLICT non duplica.

    `base_currency`: la valuta base dichiarata dall'ultimo export per
    questo conto; se data, aggiorna `accounts.currency` (valore DESCRITTIVO: nessun
    lettore lo usa per convertire). None = non toccare la colonna.
    """
    ph = _placeholder(dialect)
    if dialect == DIALECT_POSTGRES:
        cur.execute(
            f"""
            INSERT INTO accounts (source, name, type, institution, currency)
            VALUES ('ibkr', {ph}, 'broker', 'Interactive Brokers', {ph})
            ON CONFLICT (source, name) DO UPDATE SET name = EXCLUDED.name,
                currency = COALESCE(EXCLUDED.currency, accounts.currency)
            RETURNING id
            """,
            (account_id, base_currency),
        )
        row = cur.fetchone()
        return int(row[0])
    else:
        # sqlite: INSERT OR IGNORE poi SELECT dell'id
        cur.execute(
            f"""
            INSERT OR IGNORE INTO accounts (source, name, type, institution, currency)
            VALUES ('ibkr', {ph}, 'broker', 'Interactive Brokers', {ph})
            """,
            (account_id, base_currency),
        )
        if base_currency is not None:
            cur.execute(
                f"UPDATE accounts SET currency = {ph} WHERE source='ibkr' AND name={ph}",
                (base_currency, account_id),
            )
        cur.execute(
            f"SELECT id FROM accounts WHERE source='ibkr' AND name={ph}",
            (account_id,),
        )
        return int(cur.fetchone()[0])


def _upsert_positions(cur, dialect: str, account_pk: int, rows: Iterable[PositionRow]) -> int:
    ph = _placeholder(dialect)
    cols = (
        "(account_id, symbol, asset_class, quantity, avg_cost, market_value, "
        "market_value_base, fx_rate, sub_category, currency, as_of_date, isin, conid, "
        "base_currency)"
    )
    # base_currency si scrive all'inserimento e non si aggiorna mai;
    # market_value_base/fx_rate solo a parità di base (_se_stessa_base).
    values = ", ".join([ph] * 14)
    values = f"({values})"
    e = _excluded(dialect)
    conflict = f"""
            ON CONFLICT (account_id, symbol, as_of_date) DO UPDATE SET
                asset_class = {e}.asset_class,
                quantity = {e}.quantity,
                avg_cost = {e}.avg_cost,
                market_value = {e}.market_value,
                {_se_stessa_base("positions", "market_value_base", dialect)},
                {_se_stessa_base("positions", "fx_rate", dialect)},
                sub_category = {e}.sub_category,
                currency = {e}.currency,
                isin = {e}.isin,
                conid = {e}.conid
        """
    sql = f"INSERT INTO positions {cols} VALUES {values} {conflict}"
    n = 0
    for r in rows:
        cur.execute(
            sql,
            (
                account_pk, r.symbol, r.asset_class, _num(r.quantity), _num(r.avg_cost),
                _num(r.market_value), _num(r.market_value_base), _num(r.fx_rate),
                r.sub_category, r.currency, r.as_of_date.isoformat(), r.isin, r.conid,
                r.base_currency,
            ),
        )
        n += 1
    return n


def _upsert_balances(cur, dialect: str, account_pk: int, rows: Iterable[BalanceRow]) -> int:
    """Saldi IBKR: base = valuta del saldo ((a)).

    `balance` si aggiorna sempre; `balance_base`/`fx_rate` solo se la riga ha già la
    stessa base: un saldo nato a base EUR (convertito dal backfill BCE)
    resta del backfill.
    """
    ph = _placeholder(dialect)
    cols = "(account_id, balance, currency, as_of_date, base_currency, balance_base, fx_rate)"
    values = "(" + ", ".join([ph] * 7) + ")"
    e = _excluded(dialect)
    conflict = f"""
            ON CONFLICT (account_id, currency, as_of_date) DO UPDATE SET
                balance = {e}.balance,
                {_se_stessa_base("balances", "balance_base", dialect)},
                {_se_stessa_base("balances", "fx_rate", dialect)}
        """
    sql = f"INSERT INTO balances {cols} VALUES {values} {conflict}"
    n = 0
    for r in rows:
        cur.execute(
            sql,
            (account_pk, _num(r.balance), r.currency, r.as_of_date.isoformat(),
             r.base_currency, _num(r.balance_base), _num(r.fx_rate)),
        )
        n += 1
    return n


def _upsert_snapshots(cur, dialect: str, rows: Iterable[NetWorthSnapshot]) -> int:
    ph = _placeholder(dialect)
    cols = "(snapshot_date, total_assets, total_liabilities, net_worth, currency_ref, breakdown_json)"
    values = f"({ph}, {ph}, 0, {ph}, {ph}, {ph})"
    if dialect == DIALECT_POSTGRES:
        conflict = """
            ON CONFLICT (snapshot_date, currency_ref) DO UPDATE SET
                total_assets = EXCLUDED.total_assets,
                net_worth = EXCLUDED.net_worth,
                breakdown_json = EXCLUDED.breakdown_json
        """
    else:
        conflict = """
            ON CONFLICT (snapshot_date, currency_ref) DO UPDATE SET
                total_assets = excluded.total_assets,
                net_worth = excluded.net_worth,
                breakdown_json = excluded.breakdown_json
        """
    sql = f"INSERT INTO net_worth_snapshots {cols} VALUES {values} {conflict}"
    n = 0
    for r in rows:
        # net_worth = total_assets - total_liabilities (qui liabilities=0)
        net_worth = r.total_assets
        breakdown = _breakdown_json(r)
        cur.execute(
            sql,
            (
                r.snapshot_date.isoformat(), _num(r.total_assets), _num(net_worth),
                r.currency_ref, breakdown,
            ),
        )
        n += 1
    return n


def _breakdown_json(snap: NetWorthSnapshot) -> str:
    """Allocazione cash/stock come JSON (string), portabile tra Postgres e sqlite."""
    import json

    def _f(v: Decimal | None):
        return float(v) if v is not None else None

    return json.dumps({"cash": _f(snap.cash), "stock": _f(snap.stock)})


def _upsert_transactions(cur, dialect: str, account_pk: int, rows: Iterable[TransactionRow]) -> int:
    """Inserisce/aggiorna depositi e prelievi con idempotenza su raw_ref."""
    ph = _placeholder(dialect)
    cols = ("(account_id, date, amount, currency, amount_base, fx_rate, "
            "counterparty, description, category, is_recurring, raw_ref, base_currency)")
    values = "(" + ", ".join([ph] * 12) + ")"
    # base_currency: solo all'inserimento; amount_base/fx_rate solo a parità di base
    # (vedi _se_stessa_base)
    e = _excluded(dialect)
    set_clause = f"""
            amount = {e}.amount, currency = {e}.currency,
            {_se_stessa_base("transactions", "amount_base", dialect)},
            {_se_stessa_base("transactions", "fx_rate", dialect)},
            counterparty = {e}.counterparty, description = {e}.description,
            category = {e}.category
    """
    conflict = f"ON CONFLICT (raw_ref) DO UPDATE SET {set_clause}"
    sql = f"INSERT INTO transactions {cols} VALUES {values} {conflict}"
    n = 0
    for r in rows:
        # counterparty: per i dividendi/ritenute è il titolo pagante (symbol),
        # usato dall'aggregazione by_symbol dell'API; per i depositi resta "IBKR".
        counterparty = r.symbol or "IBKR"
        cur.execute(sql, (
            account_pk, r.date.isoformat(), _num(r.amount), r.currency,
            _num(r.amount_base), _num(r.fx_rate), counterparty, r.description,
            r.category, False, r.raw_ref,  # is_recurring: BOOLEAN su Postgres (non 0/smallint)
            r.base_currency,
        ))
        n += 1
    return n


_TRADE_COLS = (
    "account_id", "transaction_id", "transaction_type", "trade_id", "trade_date", "settle_date", "symbol", "isin",
    "asset_category", "sub_category", "buy_sell", "quantity", "trade_price",
    "currency", "proceeds", "commission", "commission_currency", "proceeds_base",
    "commission_base", "fx_rate", "is_fx_conversion", "conid", "exchange",
    "level_of_detail",
    "description",
    "base_currency",
)


def _replace_legacy_trades(cur, dialect: str, rows: list[TradeRow]) -> int:
    """Elimina le righe LEGACY (pre-migrazione 008) delle operazioni che si stanno
    per riscrivere. Ritorna quante ne ha eliminate.

    Prima della 008 la chiave era `trade_id` e `transaction_id` non esisteva: un
    database piu' vecchio ha righe con transaction_id NULL. L'upsert
    nuovo è su transaction_id, quindi non le «vede»: senza questo passo il primo
    import le AFFIANCHEREBBE alle righe nuove e ogni operazione conterebbe doppio.

    Sicuro perché: (1) tocca SOLO righe con transaction_id NULL, (2) SOLO dei
    trade_id presenti nel lotto che si sta scrivendo — che quindi le rimpiazza
    subito con le righe complete, (3) gira nella stessa transazione della
    scrittura (write_normalized fa un unico commit): se qualcosa fallisce, rollback
    e le righe legacy restano. Dopo il primo re-import di ogni periodo non trova
    più nulla ed è un no-op.
    """
    trade_ids = sorted({r.trade_id for r in rows})
    if not trade_ids:
        return 0
    ph = _placeholder(dialect)
    n = 0
    # a blocchi: evita liste IN() enormi su un backfill pluriennale
    for i in range(0, len(trade_ids), 500):
        blocco = trade_ids[i:i + 500]
        cur.execute(
            "DELETE FROM trades WHERE transaction_id IS NULL AND trade_id IN ("
            + ", ".join([ph] * len(blocco)) + ")",
            blocco,
        )
        n += max(cur.rowcount or 0, 0)
    return n


def _upsert_trades(cur, dialect: str, account_pk: int, rows: Iterable[TradeRow]) -> int:
    """Inserisce/aggiorna le righe operazione con idempotenza su transaction_id.

    L'export Flex è YearToDate: il job notturno riporta le STESSE righe ogni
    notte. Senza upsert in 9 mesi ci sarebbero ~270 copie di ogni acquisto, e il
    pannello «quanto mi costa investire» direbbe numeri assurdi.

    La chiave è `transaction_id` (una riga per RIGA di IBKR), NON `trade_id`:
    un'operazione annullata e ri-registrata ha tre righe con lo stesso trade_id
    (originale, cancellazione, ri-registrazione) e servono tutte e tre perché la
    commissione torni con la cassa di IBKR (migr. 008).
    Le colonne aggiornate sono tutte tranne la chiave: se IBKR rettifica una
    commissione, il valore nuovo sostituisce il vecchio in place.
    """
    ph = _placeholder(dialect)
    cols = "(" + ", ".join(_TRADE_COLS) + ")"
    values = "(" + ", ".join([ph] * len(_TRADE_COLS)) + ")"
    e = _excluded(dialect)
    # base_currency: solo all'inserimento; colonne in base solo a parità di base
    # (vedi _se_stessa_base)
    updatable = [c for c in _TRADE_COLS if c not in ("transaction_id", "base_currency")]
    set_clause = ", ".join(
        _se_stessa_base("trades", c, dialect) if c in _TRADE_COLS_IN_BASE
        else f"{c} = {e}.{c}"
        for c in updatable)
    sql = (f"INSERT INTO trades {cols} VALUES {values} "
           f"ON CONFLICT (transaction_id) DO UPDATE SET {set_clause}")
    n = 0
    for r in rows:
        cur.execute(sql, (
            account_pk, r.transaction_id, r.transaction_type, r.trade_id,
            r.trade_date.isoformat(),
            r.settle_date.isoformat() if r.settle_date else None,
            r.symbol, r.isin, r.asset_category, r.sub_category, r.buy_sell,
            _num(r.quantity), _num(r.trade_price), r.currency, _num(r.proceeds),
            _num(r.commission), r.commission_currency, _num(r.proceeds_base),
            _num(r.commission_base), _num(r.fx_rate),
            # BOOLEAN su Postgres, INTEGER 0/1 su sqlite: bool() va bene per entrambi
            bool(r.is_fx_conversion), r.conid, r.exchange, r.level_of_detail,
            r.description, r.base_currency,
        ))
        n += 1
    return n


# colonne di trades espresse nella valuta base
_TRADE_COLS_IN_BASE = ("proceeds_base", "commission_base", "fx_rate")


_CA_COLS = (
    "account_id", "transaction_id", "action_id", "action_type", "report_date",
    "action_date", "symbol", "conid", "isin", "asset_category", "sub_category",
    "currency", "quantity", "amount", "proceeds", "value", "fx_rate",
    "level_of_detail", "description", "base_currency",
)


def _upsert_corporate_actions(cur, dialect: str, account_pk: int,
                              rows: Iterable[CorporateActionRow]) -> int:
    """Upsert idempotente delle azioni societarie (chiave transaction_id, migr. 009).

    L'export è YearToDate: la stessa riga torna ogni notte fino a fine anno, quindi
    senza upsert un raggruppamento verrebbe applicato a ogni run.
    """
    ph = _placeholder(dialect)
    cols = "(" + ", ".join(_CA_COLS) + ")"
    values = "(" + ", ".join([ph] * len(_CA_COLS)) + ")"
    e = _excluded(dialect)
    # base_currency: solo all'inserimento; fx_rate (= fxRateToBase) solo a parità di
    # base (vedi _se_stessa_base)
    set_clause = ", ".join(
        _se_stessa_base("corporate_actions", c, dialect) if c == "fx_rate"
        else f"{c} = {e}.{c}"
        for c in _CA_COLS if c not in ("transaction_id", "base_currency"))
    sql = (f"INSERT INTO corporate_actions {cols} VALUES {values} "
           f"ON CONFLICT (transaction_id) DO UPDATE SET {set_clause}")
    n = 0
    for r in rows:
        cur.execute(sql, (
            account_pk, r.transaction_id, r.action_id, r.action_type,
            r.report_date.isoformat(),
            r.action_date.isoformat() if r.action_date else None,
            r.symbol, r.conid, r.isin, r.asset_category, r.sub_category, r.currency,
            _num(r.quantity), _num(r.amount), _num(r.proceeds), _num(r.value),
            _num(r.fx_rate), r.level_of_detail, r.description, r.base_currency,
        ))
        n += 1
    return n

class ExportIncoerente(ValueError):
    """L'export IBKR è incoerente: si rifiuta per intero, nulla scritto.

    Un CAMBIO di valuta base rispetto al DB NON è incoerenza (è un dato: ogni riga
    porta la sua base). Incoerente è un export che non permette di etichettare le
    righe senza indovinare: basi miste negli snapshot, più conti, righe con valori
    in base senza una base dichiarata. `run.py` lo traduce in exit 5.
    """


# Liste di NormalizedData con righe che portano valori nella base DICHIARATA (i saldi
# no: base = nativa).
_TABELLE_BASE_DICHIARATA = ("positions", "transactions", "trades", "corporate_actions")


def check_export_coherence(data: NormalizedData) -> str | None:
    """Controlla che l'export sia etichettabile senza indovinare.

    Funzione PURA (non tocca il DB): si esegue sull'export intero prima del filtro
    di immutabilita' (`run.py`) e di nuovo in `write_normalized`, sempre PRIMA di qualunque
    scrittura. Rifiuta (ExportIncoerente) se:
      1. gli snapshot NAV dichiarano più di una valuta, o uno snapshot non ne
         dichiara nessuna (basi miste / base mancante);
      2. gli snapshot NAV vengono da più di un `accountId` (
         `net_worth_snapshots` è la serie di un solo conto);
      3. una riga con valori in base (`*_base`/`fx_rate`) non ha una base
         dichiarata (`base_currency` None: la base non si inventa).

    Returns:
        la valuta base dichiarata dagli snapshot (None se l'export non ne ha).
    """
    valute = {(s.currency_ref or "").strip().upper() for s in data.snapshots}
    if "" in valute:
        n = sum(1 for s in data.snapshots if not (s.currency_ref or "").strip())
        raise ExportIncoerente(
            f"export IBKR incoerente: {n} snapshot NAV senza valuta dichiarata: "
            "import rifiutato, nulla scritto")
    if len(valute) > 1:
        raise ExportIncoerente(
            "export IBKR incoerente: gli snapshot NAV dichiarano più valute base "
            f"({', '.join(sorted(valute))}): import rifiutato, nulla scritto")
    conti = {(s.account_id or "").strip() for s in data.snapshots}
    if len(conti) > 1:
        raise ExportIncoerente(
            f"export IBKR incoerente: snapshot NAV di {len(conti)} conti diversi "
            "(net_worth_snapshots è la serie di un solo conto): "
            "import rifiutato, nulla scritto")
    senza_base = {
        nome: n for nome in _TABELLE_BASE_DICHIARATA
        if (n := sum(1 for r in getattr(data, nome) if not r.base_currency))
    }
    if senza_base:
        dettaglio = ", ".join(f"{k}={v}" for k, v in sorted(senza_base.items()))
        raise ExportIncoerente(
            "export IBKR incoerente: righe con valori in valuta base ma lo statement "
            f"non dichiara la valuta base (EquitySummaryByReportDateInBase) [{dettaglio}]: "
            "import rifiutato, nulla scritto")
    return next(iter(valute)) if valute else None


def _segnala_serie_parallele(cur, base_export: str | None,
                             data: NormalizedData) -> None:
    """WARNING (una volta per run) se in DB c'è già una serie NAV in un'altra valuta.

    Non è un errore: le serie coesistono, la lettura sceglie
    «nativa-prima». Si logga per traccia, con le date coperte da ciascuna.
    """
    if base_export is None:
        return
    cur.execute(
        "SELECT currency_ref, MIN(snapshot_date), MAX(snapshot_date), COUNT(*) "
        "FROM net_worth_snapshots GROUP BY currency_ref ORDER BY currency_ref")
    altre = [r for r in cur.fetchall() if (r[0] or "").upper() != base_export]
    if not altre:
        return
    date_export = [s.snapshot_date for s in data.snapshots]
    logger.warning(
        "valuta base dichiarata %s (export %s → %s), in DB anche %s: serie parallele "
        "(la lettura sceglie la nativa per data)",
        base_export, min(date_export), max(date_export),
        "; ".join(f"{r[0]} {r[1]} → {r[2]} ({r[3]} snapshot)" for r in altre))


def write_normalized(conn, data: NormalizedData, *, dialect: str = DIALECT_POSTGRES) -> dict:
    """Scrive le righe normalizzate in modo IDEMPOTENTE.

    Args:
        conn: connessione DB-API 2.0 (psycopg per Postgres, sqlite3 per i test).
        data: risultato di normalize().
        dialect: 'postgres' (run reale) o 'sqlite' (test di idempotenza).

    Returns:
        Conteggi delle righe processate per tabella.

    Raises:
        ExportIncoerente: export non etichettabile senza indovinare (
            controllo fatto prima di ogni scrittura: nulla viene scritto). Un cambio
            di valuta base rispetto al DB NON è un errore: le serie coesistono.
    """
    base_export = check_export_coherence(data)
    cur = conn.cursor()
    _segnala_serie_parallele(cur, base_export, data)
    counts = {"positions": 0, "balances": 0, "snapshots": 0, "transactions": 0,
              "trades": 0, "corporate_actions": 0}

    # raggruppa le righe per account IBKR e risolve l'id interno una sola volta
    account_pks: dict[str, int] = {}

    def pk_for(account_id: str) -> int:
        if account_id not in account_pks:
            account_pks[account_id] = _ensure_account(cur, dialect, account_id)
        return account_pks[account_id]

    # accounts.currency = base dichiarata dall'ultimo export (descrittivo)
    for acc in sorted({s.account_id for s in data.snapshots if s.account_id}):
        account_pks[acc] = _ensure_account(cur, dialect, acc, base_export)

    for r in data.positions:
        counts["positions"] += _upsert_positions(cur, dialect, pk_for(r.account_id), [r])
    for r in data.balances:
        counts["balances"] += _upsert_balances(cur, dialect, pk_for(r.account_id), [r])
    counts["snapshots"] += _upsert_snapshots(cur, dialect, data.snapshots)
    for r in data.transactions:
        counts["transactions"] += _upsert_transactions(cur, dialect, pk_for(r.account_id), [r])
    # righe legacy pre-008 delle stesse operazioni: sostituite, non affiancate
    legacy = _replace_legacy_trades(cur, dialect, data.trades)
    if legacy:
        logger.info("trades: %d righe legacy (senza transaction_id) sostituite", legacy)
    for r in data.trades:
        counts["trades"] += _upsert_trades(cur, dialect, pk_for(r.account_id), [r])
    for r in data.corporate_actions:
        counts["corporate_actions"] += _upsert_corporate_actions(
            cur, dialect, pk_for(r.account_id), [r])

    conn.commit()
    return counts
