"""Fixture SINTETICHE per i test del backfill Revolut CSV.

NB: NESSUN dato reale. Lo statement qui sotto è INVENTATO ma
replica fedelmente la struttura del consolidato Revolut:
- parte summary con sezioni 'Personal Account (CCY)' SENZA tabelle;
- parte 'Transaction Statements' con tabelle (header ripetibile nella sezione);
- righe 'Total' e separatori '---------';
- formati importo per valuta: €x | $x (€y) | x CHF (€y) | M$x (€y);
- righe IDENTICHE nello stesso giorno (indice di occorrenza nel raw_ref);
- sezione pocket ('Gadget (EUR)') da IGNORARE;
- valuta senza conto in DB (MXN) da SALTARE con conteggio.

Il DB sqlite in-memory replica uno scenario tipico: 2 conti EUR Revolut (quello
giusto = più transazioni EB), USD con EB, CHF senza transazioni (fallback cutoff),
un conto EUR NON Revolut (Buddy Bank) che non deve interferire.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"

# sqlite3 non gestisce nativamente Decimal: adapter Decimal->str (solo per i test).
sqlite3.register_adapter(Decimal, str)


# --- statement consolidato sintetico ------------------------------------------
# Cutoff attesi (dal DB sotto): EUR=2026-05-07, USD=2026-05-09, CHF=fallback 2026-05-07.
STATEMENT_CSV = '''"Current Accounts Summaries",,,,,,,
,,,,,,,
"Personal Account (EUR)",,,,,,,
,,,,,,,
"Current account details",,,,,,,
"Account Number (IBAN)","DE89370400440532013000","Opening date","Mar 11, 2024",,,,
,,,,,,,
"Deposit value",,,,,,,
,,"Opening balance",€310.00,,,,
,,"Closing balance","€1,846.95",,,,
,,,,,,,
---------,,,,,,,
,,,,,,,
"Current Accounts Transaction Statements",,,,,,,
,,,,,,,
"Personal Account (EUR)",,,,,,,
,,,,,,,
"Transaction statement",,,,,,,
Date,Description,Category,"Money in/out",Balance,"Tax withheld","Other taxes",Fees
"Feb 9, 2026","Example Grocer",Merchant,-€14.30,"€1,185.70",€0.00,€0.00,€0.00
"Feb 9, 2026","Example Grocer",Merchant,-€14.30,"€1,171.40",€0.00,€0.00,€0.00
"Feb 17, 2026","To pocket EUR Trips from EUR",Others,-€60.00,"€1,111.40",€0.00,€0.00,€0.00
"Mar 2, 2026","Apple Pay top-up by *1234","Top up","€750.00","€1,861.40",€0.00,€0.00,€0.00
Total,,,"€1,861.40",,€0.00,€0.00,€0.00
,,,,,,,
Date,Description,Category,"Money in/out",Balance,"Tax withheld","Other taxes",Fees
"Mar 14, 2026","Card Issuance Fee",Fees,-€6.45,"€1,854.95",€0.00,€0.00,€0.00
"May 12, 2026","Sample Post-Cutoff Store",Merchant,-€8.00,"€1,846.95",€0.00,€0.00,€0.00
Total,,,"€1,846.95",,€0.00,€0.00,€0.00
,,,,,,,
---------,,,,,,,
,,,,,,,
"Personal Account (USD)",,,,,,,
,,,,,,,
"Transaction statement",,,,,,,
Date,Description,Category,"Money in/out",Balance,"Tax withheld","Other taxes",Fees
"Apr 3, 2026","Exchanged to USD",Exchange,"$180.00 (€165.60)","$180.00 (€165.60)","$0.00 (€0.00)","$0.00 (€0.00)","$0.00 (€0.00)"
"Apr 8, 2026","Demo Airline",Merchant,"-$40.00 (-€36.80)","$140.00 (€128.80)","$0.00 (€0.00)","$0.00 (€0.00)","$0.00 (€0.00)"
"May 14, 2026","Shop Post Cutoff",Merchant,"-$2.50 (-€2.30)","$137.50 (€126.50)","$0.00 (€0.00)","$0.00 (€0.00)","$0.00 (€0.00)"
Total,,,"$137.50 (€126.50)",,"$0.00 (€0.00)","$0.00 (€0.00)","$0.00 (€0.00)"
,,,,,,,
---------,,,,,,,
,,,,,,,
"Personal Account (CHF)",,,,,,,
,,,,,,,
"Transaction statement",,,,,,,
Date,Description,Category,"Money in/out",Balance,"Tax withheld","Other taxes",Fees
"Apr 22, 2026","Cash withdrawal at Demo Rail Station",ATM,"-40.00 CHF (-€41.80)","360.00 CHF (€376.20)","0.00 CHF (€0.00)","0.00 CHF (€0.00)","0.00 CHF (€0.00)"
"May 7, 2026","Sample Market",Merchant,"-12.60 CHF (-€13.17)","347.40 CHF (€363.04)","0.00 CHF (€0.00)","0.00 CHF (€0.00)","0.00 CHF (€0.00)"
Total,,,"347.40 CHF (€363.04)",,"0.00 CHF (€0.00)","0.00 CHF (€0.00)","0.00 CHF (€0.00)"
,,,,,,,
---------,,,,,,,
,,,,,,,
"Personal Account (MXN)",,,,,,,
,,,,,,,
"Transaction statement",,,,,,,
Date,Description,Category,"Money in/out",Balance,"Tax withheld","Other taxes",Fees
"Jan 16, 2026","Exchanged to MXN",Exchange,"M$4,120.00 (€196.20)","M$4,120.00 (€196.20)","M$0.00 (€0.00)","M$0.00 (€0.00)","M$0.00 (€0.00)"
Total,,,"M$4,120.00 (€196.20)",,"M$0.00 (€0.00)","M$0.00 (€0.00)","M$0.00 (€0.00)"
,,,,,,,
---------,,,,,,,
,,,,,,,
"Gadget (EUR)",,,,,,,
,,,,,,,
"Transaction statement",,,,,,,
Date,Description,Category,"Money in/out",Balance,"Tax withheld","Other taxes",Fees
"Feb 20, 2026","To pocket EUR Gadget from EUR",Others,€35.00,€35.00,€0.00,€0.00,€0.00
Total,,,€35.00,,€0.00,€0.00,€0.00
,,,,,,,
---------,,,,,,,
'''


@pytest.fixture()
def statement_csv() -> str:
    return STATEMENT_CSV


# --- DB sqlite in-memory con lo scenario conti/transazioni EB -------------------

_ACCOUNTS = [
    # (source, name, type, currency, institution)
    ("enablebanking", "hash-rev-eur-a", "bank", "EUR", "Revolut"),   # id 1: 3 tx EB
    ("enablebanking", "hash-rev-eur-b", "bank", "EUR", "Revolut"),   # id 2: 1 tx EB
    ("enablebanking", "hash-rev-usd", "bank", "USD", "Revolut"),     # id 3: 1 tx EB
    ("enablebanking", "hash-rev-chf", "bank", "CHF", "Revolut"),     # id 4: 0 tx
    ("enablebanking", "hash-buddy-eur", "bank", "EUR", "Buddy Bank"),  # id 5: NON Revolut
]

_EB_TRANSACTIONS = [
    # (account_id, date, amount, currency, raw_ref) — finestra EB esistente
    (1, "2026-05-07", "-17.40", "EUR", "eb:ref-eur-0001"),  # min EUR -> cutoff EUR
    (1, "2026-06-03", "-9.20", "EUR", "eb:ref-eur-0002"),
    (1, "2026-06-05", "425.00", "EUR", "eb:ref-eur-0003"),
    (2, "2026-05-15", "-4.60", "EUR", "eb:ref-eur-0004"),
    (3, "2026-05-09", "-26.00", "USD", "eb:ref-usd-0001"),  # min USD -> cutoff USD
    # Buddy Bank più vecchia di tutte: NON deve entrare nei cutoff Revolut
    (5, "2026-04-28", "-2.00", "EUR", "eb:ref-buddy-0001"),
]


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    for acc in _ACCOUNTS:
        c.execute(
            "INSERT INTO accounts (source, name, type, currency, institution) "
            "VALUES (?, ?, ?, ?, ?)", acc)
    for tx in _EB_TRANSACTIONS:
        c.execute(
            "INSERT INTO transactions (account_id, date, amount, currency, raw_ref, base_currency) "
            "VALUES (?, ?, ?, ?, ?, 'EUR')", tx)
    c.commit()
    yield c
    c.close()
