"""Chiave d'idempotenza per conto: `eb:<identification_hash>:<entry_reference>`.

Su Revolut i giroconti fra i sottoconti in
valuta dello stesso titolare condividono lo STESSO `entry_reference` sui due conti. Con la
chiave globale `eb:<entry_reference>` l'upsert teneva una sola gamba (quella del primo conto
scritto) e l'altra spariva. Qui: le due gambe convivono, il secondo run non duplica, e lo
scrittore rifiuta di partire se in DB restano chiavi nel formato vecchio (migrazione 013 non
applicata), invece di duplicare in silenzio tutti i movimenti degli ultimi 89 giorni.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.enablebanking.db import (
    DIALECT_SQLITE,
    ChiaviNonMigrate,
    write_normalized,
)
from connectors.enablebanking.normalize import (
    NormalizedData,
    aggiungi_conto,
    normalize_conto,
    normalize_transactions,
    raw_ref_eb,
)

OGGI = date(2026, 10, 1)
SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"
sqlite3.register_adapter(Decimal, str)


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _tx(ref: str, ind: str, amount: str, ccy: str) -> dict:
    return {
        "entry_reference": ref, "status": "BOOK", "credit_debit_indicator": ind,
        "transaction_amount": {"amount": amount, "currency": ccy},
        "booking_date": "2026-09-30",
    }


def _conto(hash_: str, ccy: str, txs: list[dict]):
    return normalize_conto({"identification_hash": hash_, "currency": ccy},
                           {"balances": []}, {"transactions": txs}, OGGI)


def _giroconto() -> NormalizedData:
    """Cambio EUR -> USD fra due sottoconti Revolut: stesso entry_reference sulle due gambe."""
    data = NormalizedData(fetch_date=OGGI)
    aggiungi_conto(data, _conto("hash-eur", "EUR", [_tx("giro-1", "DBIT", "100.00", "EUR")]))
    aggiungi_conto(data, _conto("hash-usd", "USD", [_tx("giro-1", "CRDT", "110.00", "USD")]))
    return data


def _righe(conn) -> list[tuple]:
    return conn.execute(
        "SELECT a.name, t.amount, t.raw_ref FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id ORDER BY a.name").fetchall()


def test_raw_ref_contiene_conto_e_entry_reference():
    assert raw_ref_eb("hash-x", "ref-1") == "eb:hash-x:ref-1"


def test_normalize_usa_la_chiave_del_conto():
    rows, _, _ = normalize_transactions({"transactions": [_tx("r1", "DBIT", "5", "EUR")]}, "h1")
    assert rows[0].raw_ref == "eb:h1:r1"


def test_sottoconti_multivaluta_usano_l_hash_del_padre():
    # PayPal: un conto XXX scomposto in <hash>:EUR / <hash>:USD; la chiave resta sul padre,
    # così non cambia se una valuta compare o sparisce.
    conto = _conto("pp", "XXX", [_tx("p1", "DBIT", "5", "EUR"), _tx("p2", "DBIT", "7", "USD")])
    assert {t.raw_ref for t in conto.transactions} == {"eb:pp:p1", "eb:pp:p2"}
    assert {t.account_key for t in conto.transactions} == {"pp:EUR", "pp:USD"}


def test_le_due_gambe_del_giroconto_convivono(conn):
    write_normalized(conn, _giroconto(), dialect=DIALECT_SQLITE)
    righe = _righe(conn)
    assert len(righe) == 2
    assert {(nome, float(imp)) for nome, imp, _ in righe} == {
        ("hash-eur", -100.0), ("hash-usd", 110.0)}


def test_secondo_run_non_duplica(conn):
    write_normalized(conn, _giroconto(), dialect=DIALECT_SQLITE)
    write_normalized(conn, _giroconto(), dialect=DIALECT_SQLITE)
    assert len(_righe(conn)) == 2


def test_rifiuta_di_scrivere_con_chiavi_vecchie_in_db(conn):
    # un DB prima della migrazione 013: righe col formato `eb:<entry_reference>`.
    write_normalized(conn, _giroconto(), dialect=DIALECT_SQLITE)
    conn.execute("UPDATE transactions SET raw_ref = 'eb:giro-1' WHERE raw_ref = 'eb:hash-eur:giro-1'")
    conn.commit()
    with pytest.raises(ChiaviNonMigrate, match="013"):
        write_normalized(conn, _giroconto(), dialect=DIALECT_SQLITE)
    conn.rollback()
    # nulla di nuovo scritto: niente doppioni della riga vecchia
    assert len(_righe(conn)) == 2


def test_righe_non_eb_dello_stesso_conto_non_bloccano(conn):
    # storico da CSV (revcsv:) agganciato a un conto EB: non è una chiave EB, non si tocca
    write_normalized(conn, _giroconto(), dialect=DIALECT_SQLITE)
    acc = conn.execute("SELECT id FROM accounts WHERE name = 'hash-eur'").fetchone()[0]
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, raw_ref, base_currency) "
        "VALUES (?, '2024-01-01', -1, 'EUR', 'revcsv:abc', 'EUR')", (acc,))
    conn.commit()
    write_normalized(conn, _giroconto(), dialect=DIALECT_SQLITE)
    assert len(_righe(conn)) == 3
