"""Fixture SINTETICHE per i test del connettore Alpian CSV.

NB: NESSUN dato reale. Gli estratti qui sotto sono INVENTATI ma
replicano il formato dell'export: BOM
UTF-8, fine riga LF, header con le sole intestazioni con spazi tra virgolette, date
ISO, importi col punto senza migliaia, "0" sul lato assente, saldo progressivo per
valuta, piu' valute nello stesso file, Narrative vuota per «Alpian Credit», righe
IDENTICHE nello stesso giorno (indice di occorrenza).
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"
sqlite3.register_adapter(Decimal, str)

BOM = "﻿"
HEADER = 'Currency,"Booking date","Value date",Type,Narrative,Debit,Credit,Balance\n'

# Estratto 1: 2026-10-05 -> 2026-10-16. Chiusura: CHF 3202.2 al 16/10, EUR 2 al 05/10.
STATEMENT_1 = BOM + HEADER + (
    "EUR,2026-10-05,2026-10-05,Incoming Local Payment,JANE EXAMPLE-Account check,0,2,2\n"
    "CHF,2026-10-07,2026-10-07,Domestic Clearing (DD),Example Employer AG-Salary 10/2026,0,4200,4200\n"
    "CHF,2026-10-07,2026-10-07,Outgoing Local Payment,Example Landlord-Monthly rent,1450,0,2750\n"
    "CHF,2026-10-09,2026-10-09,Debit Card Purchase,EXAMPLE GROCER;SAMPLETOWN YY,23.8,0,2726.2\n"
    "CHF,2026-10-09,2026-10-09,Debit Card Purchase,SAMPLE KIOSK;EXAMPLEVILLE XX,9.5,0,2716.7\n"
    "CHF,2026-10-09,2026-10-09,Debit Card Purchase,SAMPLE KIOSK;EXAMPLEVILLE XX,9.5,0,2707.2\n"
    "CHF,2026-10-12,2026-10-12,Alpian Credit,,0,35,2742.2\n"
    'CHF,2026-10-16,2026-10-16,Debit Card Purchase,"SAMPLE SHOP, WITH COMMA;EXAMPLEVILLE XX",180,0,2562.2\n'
    "CHF,2026-10-16,2026-10-16,Domestic Clearing (DD),Friend Example-dinner refund,0,640,3202.2\n"
)

# Estratto 2: sovrapposto al primo (dal 2026-10-09) + 3 movimenti nuovi. Le righe del
# 09/10 compaiono in ORDINE DIVERSO, quindi con Balance di riga diversi da quelli
# dell'estratto 1 (saldo di fine giornata identico): il raw_ref non deve dipendere dal
# Balance. Chiusura: CHF 2286.5 al 22/10 (l'ultima riga ha Value date 23/10).
STATEMENT_2 = BOM + HEADER + (
    "CHF,2026-10-09,2026-10-09,Debit Card Purchase,SAMPLE KIOSK;EXAMPLEVILLE XX,9.5,0,2740.5\n"
    "CHF,2026-10-09,2026-10-09,Debit Card Purchase,EXAMPLE GROCER;SAMPLETOWN YY,23.8,0,2716.7\n"
    "CHF,2026-10-09,2026-10-09,Debit Card Purchase,SAMPLE KIOSK;EXAMPLEVILLE XX,9.5,0,2707.2\n"
    "CHF,2026-10-12,2026-10-12,Alpian Credit,,0,35,2742.2\n"
    'CHF,2026-10-16,2026-10-16,Debit Card Purchase,"SAMPLE SHOP, WITH COMMA;EXAMPLEVILLE XX",180,0,2562.2\n'
    "CHF,2026-10-16,2026-10-16,Domestic Clearing (DD),Friend Example-dinner refund,0,640,3202.2\n"
    "CHF,2026-10-19,2026-10-19,Debit Card Purchase,SBB CFF FFS MOBILE TICKET;EXAMPLEVILLE XX,6.2,0,3196\n"
    "CHF,2026-10-22,2026-10-22,Outgoing Local Payment,Example Broker-Deposit,900,0,2296\n"
    "CHF,2026-10-22,2026-10-23,Debit Card Purchase,SAMPLE KIOSK;EXAMPLEVILLE XX,9.5,0,2286.5\n"
)


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    # un conto di un'altra fonte che non deve interferire
    c.execute("INSERT INTO accounts (source, name, type, currency, institution) "
              "VALUES ('enablebanking', 'hash-x', 'bank', 'EUR', 'Revolut')")
    c.commit()
    yield c
    c.close()


@pytest.fixture()
def write_csv(tmp_path):
    """Scrive un estratto su file con gli stessi byte dell'export (UTF-8, BOM nel testo)."""
    def _w(text: str, name: str = "Account statement - 2026-10-05 - 2026-10-16.csv") -> Path:
        p = tmp_path / name
        p.write_bytes(text.encode("utf-8"))
        return p
    return _w
