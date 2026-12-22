"""Test di IDEMPOTENZA della scrittura DB del connettore Enable Banking.

Dimostra in modo eseguibile che riapplicare lo stesso import NON duplica.
Stand-in: SQLite in-memory (Postgres non disponibile senza Docker sul Mac).
La logica testata è la stessa (UPSERT su chiavi univoche identiche a db/schema.sql).
Verifica su Postgres reale = prova su un Postgres reale.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.enablebanking.db import DIALECT_SQLITE, write_normalized
from connectors.enablebanking.normalize import (
    NormalizedData,
    normalize_account_details,
    normalize_balances,
    normalize_transactions,
)

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"

# sqlite3 non gestisce nativamente Decimal: adapter Decimal->str (solo per i test).
sqlite3.register_adapter(Decimal, str)


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _build_data(eur_details, eur_balances, eur_transactions,
                usd_details, usd_balances, usd_transactions) -> NormalizedData:
    """Replica ciò che fa run.fetch_and_normalize() ma da fixture sintetiche."""
    data = NormalizedData()
    for details, balances, transactions in (
        (eur_details, eur_balances, eur_transactions),
        (usd_details, usd_balances, usd_transactions),
    ):
        acc = normalize_account_details(details)
        data.accounts.append(acc)
        key = acc.identification_hash
        data.balances.extend(normalize_balances(balances, key))
        txs, n_pend, n_inv = normalize_transactions(transactions, key)
        data.transactions.extend(txs)
        data.skipped_pending += n_pend
        data.skipped_invalid += n_inv
    return data


def _count(conn, table: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_first_write_inserts_rows(conn, eur_details, eur_balances, eur_transactions,
                                  usd_details, usd_balances, usd_transactions):
    data = _build_data(eur_details, eur_balances, eur_transactions,
                       usd_details, usd_balances, usd_transactions)
    counts = write_normalized(conn, data, dialect=DIALECT_SQLITE)

    # 2 conti; balances: 1 saldo "corrente" per conto (EUR sceglie CLBD, USD ITAV) = 2;
    # transactions: 2 EUR BOOK + 1 USD BOOK = 3 (pending/invalide escluse).
    assert counts == {"accounts": 2, "balances": 2, "transactions": 3, "anticamera": 0}
    assert _count(conn, "accounts") == 2
    assert _count(conn, "balances") == 2
    assert _count(conn, "transactions") == 3


def test_reapply_does_not_duplicate(conn, eur_details, eur_balances, eur_transactions,
                                    usd_details, usd_balances, usd_transactions):
    """Rieseguire lo stesso import NON crea righe duplicate (idempotenza)."""
    data = _build_data(eur_details, eur_balances, eur_transactions,
                       usd_details, usd_balances, usd_transactions)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)

    assert _count(conn, "accounts") == 2
    assert _count(conn, "balances") == 2
    assert _count(conn, "transactions") == 3


def test_reapply_updates_transaction_value(conn, eur_details, eur_balances,
                                           eur_transactions, usd_details,
                                           usd_balances, usd_transactions):
    """Un re-import con valore aggiornato fa UPDATE in place, non una nuova riga."""
    data = _build_data(eur_details, eur_balances, eur_transactions,
                       usd_details, usd_balances, usd_transactions)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)

    # cambia l'importo di una transazione esistente (stesso raw_ref)
    target = next(t for t in data.transactions if t.raw_ref == "eb:hash-eur-stable-0001:ref-eur-0001")
    target.amount = Decimal("-99.99")
    target.amount_base = Decimal("-99.99")
    write_normalized(conn, data, dialect=DIALECT_SQLITE)

    # nessuna riga in più; valore aggiornato in place
    assert _count(conn, "transactions") == 3
    new_amount = conn.execute(
        "SELECT amount FROM transactions WHERE raw_ref = 'eb:hash-eur-stable-0001:ref-eur-0001'"
    ).fetchone()[0]
    assert float(new_amount) == pytest.approx(-99.99)


def test_balance_update_in_place(conn, eur_details, eur_balances, eur_transactions,
                                 usd_details, usd_balances, usd_transactions):
    """Un nuovo saldo per lo stesso conto/valuta/data aggiorna in place."""
    data = _build_data(eur_details, eur_balances, eur_transactions,
                       usd_details, usd_balances, usd_transactions)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)

    for b in data.balances:
        if b.account_key == "hash-eur-stable-0001" and b.balance_type == "CLBD":
            b.balance = Decimal("9999.00")
    write_normalized(conn, data, dialect=DIALECT_SQLITE)

    assert _count(conn, "balances") == 2  # nessun duplicato
    eur_bal = conn.execute(
        "SELECT b.balance FROM balances b JOIN accounts a ON a.id = b.account_id "
        "WHERE a.name = 'hash-eur-stable-0001' AND b.currency = 'EUR'"
    ).fetchone()[0]
    assert float(eur_bal) == pytest.approx(9999.00)


def test_account_name_is_stable_hash(conn, eur_details, eur_balances, eur_transactions,
                                     usd_details, usd_balances, usd_transactions):
    """accounts.name è l'identification_hash (identità stabile tra sessioni)."""
    data = _build_data(eur_details, eur_balances, eur_transactions,
                       usd_details, usd_balances, usd_transactions)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    names = {r[0] for r in conn.execute(
        "SELECT name FROM accounts WHERE source = 'enablebanking'"
    ).fetchall()}
    assert names == {"hash-eur-stable-0001", "hash-usd-stable-0002"}


def test_non_eur_valued_from_fx_rates_when_present(
    conn, eur_details, eur_balances, eur_transactions,
    usd_details, usd_balances, usd_transactions,
):
    """Se i fx_rates esistono, i non-EUR vengono valorizzati alla scrittura EB.

    Risolve EB-FX: niente più amount_base/balance_base NULL quando il tasso c'è.
    La transazione USD sintetica è del 2026-06-18; il saldo USD del 2026-06-25.
    Seminiamo un tasso USD al 2026-06-17 (venerdì): il fallback temporale lo usa
    per entrambe (più recente <= data).
    """
    # tasso USD: 1 EUR = 1.25 USD (al 2026-06-17). EUR resta base.
    conn.execute(
        "INSERT INTO fx_rates (currency, date, rate_to_eur) VALUES ('USD','2026-06-17','1.25')"
    )
    conn.commit()

    data = _build_data(eur_details, eur_balances, eur_transactions,
                       usd_details, usd_balances, usd_transactions)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)

    # transazione USD (-75.00 USD / 1.25 = -60.00 EUR), fx_rate = 1.25
    usd_tx = conn.execute(
        "SELECT amount_base, fx_rate FROM transactions WHERE raw_ref='eb:hash-usd-stable-0002:ref-usd-0001'"
    ).fetchone()
    assert float(usd_tx[0]) == pytest.approx(-60.00)
    assert float(usd_tx[1]) == pytest.approx(1.25)

    # saldo USD (300.00 / 1.25 = 240.00 EUR)
    usd_bal = conn.execute(
        "SELECT b.balance_base, b.fx_rate FROM balances b JOIN accounts a "
        "ON a.id=b.account_id WHERE a.name='hash-usd-stable-0002' AND b.currency='USD'"
    ).fetchone()
    assert float(usd_bal[0]) == pytest.approx(240.00)
    assert float(usd_bal[1]) == pytest.approx(1.25)

    # EUR invariato: amount_base = amount (-42.90), fx_rate = 1.0
    eur_tx = conn.execute(
        "SELECT amount_base, fx_rate FROM transactions WHERE raw_ref='eb:hash-eur-stable-0001:ref-eur-0001'"
    ).fetchone()
    assert float(eur_tx[0]) == pytest.approx(-42.90)
    assert float(eur_tx[1]) == pytest.approx(1.0)


def test_non_eur_stays_null_without_fx_rates(
    conn, eur_details, eur_balances, eur_transactions,
    usd_details, usd_balances, usd_transactions,
):
    """Senza fx_rates (nessun tasso), i non-EUR restano NULL (degradazione pulita)."""
    data = _build_data(eur_details, eur_balances, eur_transactions,
                       usd_details, usd_balances, usd_transactions)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    usd_tx = conn.execute(
        "SELECT amount_base, fx_rate FROM transactions WHERE raw_ref='eb:hash-usd-stable-0002:ref-usd-0001'"
    ).fetchone()
    assert usd_tx[0] is None and usd_tx[1] is None


def test_ogni_riga_dichiara_base_currency_eur(conn, eur_details, eur_balances, eur_transactions,
                                              usd_details, usd_balances, usd_transactions):
    """migr. 010: saldi e movimenti (anche USD) dichiarano base 'EUR',
    perché amount_base/balance_base sono scritti in EUR via BCE. Schema senza default:
    se il connettore dimenticasse la colonna, l'INSERT fallirebbe sul NOT NULL."""
    data = _build_data(eur_details, eur_balances, eur_transactions,
                       usd_details, usd_balances, usd_transactions)
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    for tabella in ("transactions", "balances"):
        basi = conn.execute(f"SELECT DISTINCT base_currency FROM {tabella}").fetchall()
        assert basi == [("EUR",)], tabella
    valute = {r[0] for r in conn.execute("SELECT currency FROM transactions")}
    assert "USD" in valute  # la riga non-EUR c'e' ed e' comunque a base EUR
