"""L'institution specifico (dedotto dal BIC) NON deve retrocedere al DEFAULT.

Regressione: un re-ingest in cui Buddybank NON espone il servicer
BIC fa dedurre institution=None -> INSTITUTION_DEFAULT ('Revolut'), e l'upsert
sovrascriveva il 'Buddy Bank' già salvato (split per-banca perso nella dashboard).
Fix (root cause): l'upsert non fa downgrade specifico->default; mantiene il valore
esistente quando l'incoming è il default, ma applica sempre un valore specifico.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from connectors.enablebanking.db import DIALECT_SQLITE, write_normalized
from connectors.enablebanking.normalize import (
    AccountRow,
    INSTITUTION_DEFAULT,
    NormalizedData,
)

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _write_account(conn, ident: str, institution: str, currency: str = "EUR") -> None:
    data = NormalizedData()
    data.accounts.append(
        AccountRow(
            identification_hash=ident, name=None, currency=currency, institution=institution
        )
    )
    write_normalized(conn, data, dialect=DIALECT_SQLITE)


def _institution(conn, ident: str) -> str:
    return conn.execute(
        "SELECT institution FROM accounts WHERE source='enablebanking' AND name=?",
        (ident,),
    ).fetchone()[0]


def test_default_does_not_clobber_specific_institution(conn):
    # 1) prima vista: BIC presente -> "Buddy Bank"
    _write_account(conn, "hash-buddy", "Buddy Bank")
    assert _institution(conn, "hash-buddy") == "Buddy Bank"
    # 2) re-ingest SENZA BIC -> la deduzione ricade su INSTITUTION_DEFAULT
    _write_account(conn, "hash-buddy", INSTITUTION_DEFAULT)
    # il valore specifico NON deve essere retrocesso al default
    assert _institution(conn, "hash-buddy") == "Buddy Bank"


def test_specific_institution_still_updates_over_default(conn):
    # esistente = default; un valore specifico dedotto DEVE aggiornare in place
    _write_account(conn, "hash-x", INSTITUTION_DEFAULT)
    assert _institution(conn, "hash-x") == INSTITUTION_DEFAULT
    _write_account(conn, "hash-x", "Buddy Bank")
    assert _institution(conn, "hash-x") == "Buddy Bank"


def test_first_insert_keeps_default_when_undeducible(conn):
    # primo insert con default resta default (nuovo conto, nessun valore migliore)
    _write_account(conn, "hash-new", INSTITUTION_DEFAULT)
    assert _institution(conn, "hash-new") == INSTITUTION_DEFAULT
