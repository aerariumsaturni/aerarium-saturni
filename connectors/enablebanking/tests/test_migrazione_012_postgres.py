"""Migrazione 012 eseguita DAVVERO due volte su Postgres.

SQLite non può eseguire il DDL della migrazione (IDENTITY, ADD COLUMN IF NOT EXISTS), quindi
questa prova serve un Postgres. È OPZIONALE: gira solo con `PG_TEST_ADMIN_DSN` (DSN di un
database di servizio, es. `postgresql://utente:pw@localhost:5432/postgres`). Il test crea un
database usa-e-getta con un nome proprio, ci mette lo schema minimo PRIMA della 012 (accounts,
transactions), applica la migrazione due volte, verifica e lo CANCELLA. Non tocca mai il
database di sviluppo. Senza la variabile: skip (la suite resta senza dipendenze esterne).
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

DSN = os.environ.get("PG_TEST_ADMIN_DSN", "").strip()
MIGRAZIONE = Path(__file__).resolve().parents[3] / "db" / "migrations" / "012-paypal-anticamera.sql"
ROLLBACK = MIGRAZIONE.parent / "rollback" / "012-paypal-anticamera-rollback.sql"

pytestmark = pytest.mark.skipif(not DSN, reason="PG_TEST_ADMIN_DSN non impostata: "
                                "prova su Postgres non eseguita qui")

PRIMA_DELLA_012 = """
CREATE TABLE accounts (id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, source TEXT NOT NULL,
    name TEXT NOT NULL, currency TEXT, institution TEXT, UNIQUE (source, name));
CREATE TABLE transactions (id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id BIGINT REFERENCES accounts (id), date DATE NOT NULL, amount NUMERIC(20, 4) NOT NULL,
    raw_ref TEXT NOT NULL UNIQUE);
INSERT INTO accounts (source, name, currency, institution) VALUES ('enablebanking', 'x', 'EUR', 'Revolut');
"""


@pytest.fixture()
def db_usa_e_getta():
    psycopg = pytest.importorskip("psycopg")
    nome = f"test_migr012_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{nome}"')
    dsn_db = DSN.rsplit("/", 1)[0] + "/" + nome
    try:
        with psycopg.connect(dsn_db, autocommit=True) as c:
            c.execute(PRIMA_DELLA_012)
            yield c
    finally:
        with psycopg.connect(DSN, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{nome}"')


def _schema(c) -> list[tuple]:
    return c.execute(
        "SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'public' ORDER BY 1, 2").fetchall()


def test_migrazione_012_due_volte_e_rollback(db_usa_e_getta):
    c = db_usa_e_getta
    sql = MIGRAZIONE.read_text(encoding="utf-8")
    c.execute(sql)
    dopo_1 = _schema(c)
    c.execute(sql)                                   # secondo giro: no-op
    assert _schema(c) == dopo_1
    tabelle = {r[0] for r in dopo_1}
    assert {"paypal_movimenti", "paypal_apertura"} <= tabelle
    assert ("accounts", "ultimo_fetch", "date", "YES") in dopo_1
    assert c.execute("SELECT count(*) FROM accounts").fetchone()[0] == 1   # dati intatti
    c.execute(ROLLBACK.read_text(encoding="utf-8"))
    assert {r[0] for r in _schema(c)} == {"accounts", "transactions"}
    assert "ultimo_fetch" not in {r[1] for r in _schema(c)}
