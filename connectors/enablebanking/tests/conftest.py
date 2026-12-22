"""Fixture SINTETICHE per i test del connettore Enable Banking.

NB: NESSUN dato reale. Tutte le transazioni/saldi/hash qui sotto sono
INVENTATI ma plausibili, costruiti per esercitare i casi che contano:
- segno da credit_debit_indicator (DBIT/CRDT),
- raw_ref = entry_reference (idempotenza),
- multi-valuta (EUR -> amount_base; USD -> amount_base None per vincolo FX EB-FX),
- status pending (non-BOOK) escluso dall'import,
- riga senza entry_reference (invalida) esclusa,
- più balance_type per lo stesso conto/data (scelta del saldo corrente).
"""

from __future__ import annotations

import sqlite3

import pytest

BANK_ACCESSES = """CREATE TABLE IF NOT EXISTS bank_accesses (
    id INTEGER PRIMARY KEY AUTOINCREMENT, bank TEXT NOT NULL, at TEXT NOT NULL,
    kind TEXT CHECK (kind IN ('ingest', 'retry', 'consent', 'manual')))"""


@pytest.fixture(autouse=True)
def accesses(tmp_path, monkeypatch):
    """The log of bank accesses (migration 016) on SQLite, in place of the database that the
    terminal commands and `run.py` open. Returns a function listing the rows `(bank, kind)`."""
    from connectors.enablebanking import consenso, quota

    path = tmp_path / "accesses.sqlite"

    def connect():
        conn = sqlite3.connect(path)
        conn.execute(BANK_ACCESSES)
        return conn

    monkeypatch.setattr(quota, "connect", connect)
    monkeypatch.setattr(consenso, "_load_dotenv", lambda: None)

    def rows():
        conn = connect()
        try:
            return conn.execute("SELECT bank, kind FROM bank_accesses ORDER BY id").fetchall()
        finally:
            conn.close()

    return rows


# --- Conto EUR (Revolut personale) -------------------------------------------

ACCOUNT_EUR_DETAILS = {
    "uid": "uid-effimero-eur-AAA",  # effimero: NON è l'identità stabile
    "identification_hash": "hash-eur-stable-0001",  # identità STABILE
    "name": "Revolut EUR",
    "product": "Revolut Personal",
    "currency": "EUR",
}

ACCOUNT_EUR_BALANCES = {
    "balances": [
        # due balance_type per lo stesso conto/valuta/data: si sceglie CLBD (prioritario)
        {
            "balance_amount": {"amount": "1500.00", "currency": "EUR"},
            "balance_type": "ITAV",  # interim available (fallback, NON scelto)
            "reference_date": "2026-06-25",
        },
        {
            "balance_amount": {"amount": "1450.50", "currency": "EUR"},
            "balance_type": "CLBD",  # closing booked (preferito)
            "reference_date": "2026-06-25",
        },
    ]
}

ACCOUNT_EUR_TRANSACTIONS = {
    "transactions": [
        # uscita EUR (DBIT -> amount negativo); controparte = creditor
        {
            "entry_reference": "ref-eur-0001",
            "transaction_amount": {"amount": "42.90", "currency": "EUR"},
            "credit_debit_indicator": "DBIT",
            "booking_date": "2026-06-20",
            "value_date": "2026-06-20",
            "transaction_date": None,
            "status": "BOOK",
            "creditor": {"name": "Supermercato Esselunga"},
            "debtor": {},
            "remittance_information": ["Pagamento carta", "POS 1234"],
            "bank_transaction_code": {"code": "PMNT", "sub_code": "POSD", "description": "Acquisto POS"},
        },
        # entrata EUR (CRDT -> amount positivo); controparte = debtor
        {
            "entry_reference": "ref-eur-0002",
            "transaction_amount": {"amount": "2000.00", "currency": "EUR"},
            "credit_debit_indicator": "CRDT",
            "booking_date": "2026-06-01",
            "value_date": "2026-06-01",
            "status": "BOOK",
            "creditor": {},
            "debtor": {"name": "Datore Lavoro SRL"},
            "remittance_information": ["Stipendio giugno"],
            "bank_transaction_code": {"code": "PMNT", "sub_code": "SALA", "description": "Stipendio"},
        },
        # transazione PENDING (status != BOOK): deve essere SALTATA
        {
            "entry_reference": "ref-eur-pending-0003",
            "transaction_amount": {"amount": "10.00", "currency": "EUR"},
            "credit_debit_indicator": "DBIT",
            "booking_date": "2026-06-26",
            "status": "PDNG",
            "creditor": {"name": "Bar Centrale"},
            "remittance_information": ["Autorizzazione in sospeso"],
        },
        # transazione INVALIDA: senza entry_reference -> non idempotenzabile -> SALTATA
        {
            "entry_reference": None,
            "transaction_amount": {"amount": "5.00", "currency": "EUR"},
            "credit_debit_indicator": "DBIT",
            "booking_date": "2026-06-15",
            "status": "BOOK",
            "remittance_information": ["Senza riferimento"],
        },
    ]
}


# --- Conto USD (valuta diversa da EUR: vincolo FX EB-FX) ----------------------

ACCOUNT_USD_DETAILS = {
    "uid": "uid-effimero-usd-BBB",
    "identification_hash": "hash-usd-stable-0002",
    "name": "Revolut USD",
    "product": "Revolut Personal",
    "currency": "USD",
}

ACCOUNT_USD_BALANCES = {
    "balances": [
        {
            "balance_amount": {"amount": "300.00", "currency": "USD"},
            "balance_type": "ITAV",  # unico tipo disponibile -> scelto come fallback
            "reference_date": "2026-06-25",
        },
    ]
}

ACCOUNT_USD_TRANSACTIONS = {
    "transactions": [
        # uscita USD (DBIT); valuta != EUR -> amount_base None, fx_rate None
        {
            "entry_reference": "ref-usd-0001",
            "transaction_amount": {"amount": "75.00", "currency": "USD"},
            "credit_debit_indicator": "DBIT",
            "booking_date": "2026-06-18",
            "status": "BOOK",
            "creditor": {"name": "Amazon US"},
            "remittance_information": ["Acquisto online"],
            "exchange_rate": "1.08",
            "bank_transaction_code": {"code": "PMNT", "sub_code": "CCRD", "description": "Carta"},
        },
    ]
}


@pytest.fixture()
def eur_details():
    return dict(ACCOUNT_EUR_DETAILS)


@pytest.fixture()
def eur_balances():
    return {"balances": [dict(b) for b in ACCOUNT_EUR_BALANCES["balances"]]}


@pytest.fixture()
def eur_transactions():
    return {"transactions": [dict(t) for t in ACCOUNT_EUR_TRANSACTIONS["transactions"]]}


@pytest.fixture()
def usd_details():
    return dict(ACCOUNT_USD_DETAILS)


@pytest.fixture()
def usd_balances():
    return {"balances": [dict(b) for b in ACCOUNT_USD_BALANCES["balances"]]}


@pytest.fixture()
def usd_transactions():
    return {"transactions": [dict(t) for t in ACCOUNT_USD_TRANSACTIONS["transactions"]]}
