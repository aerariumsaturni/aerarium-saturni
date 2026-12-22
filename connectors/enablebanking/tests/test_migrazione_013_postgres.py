"""Migrazione 013 (chiave per conto) eseguita DAVVERO su Postgres, poi lo scrittore EB vero.

Come la prova della 012: OPZIONALE, gira solo con `PG_TEST_ADMIN_DSN`. Crea un database
usa-e-getta con lo schema completo (db/schema.sql), ci mette righe nel formato VECCHIO
(`eb:<entry_reference>`), applica la 013 due volte, verifica le chiavi, lancia
`write_normalized` sul DB migrato (nessun doppione, entra la gamba mancante del giroconto),
prova il rollback (rifiutato per la collisione) e cancella il database.
"""

from __future__ import annotations

import os
import uuid
from datetime import date
from pathlib import Path

import pytest

from connectors.enablebanking.db import DIALECT_POSTGRES, ChiaviNonMigrate, write_normalized
from connectors.enablebanking.normalize import NormalizedData, aggiungi_conto, normalize_conto

DSN = os.environ.get("PG_TEST_ADMIN_DSN", "").strip()
RADICE = Path(__file__).resolve().parents[3]
SCHEMA = RADICE / "db" / "schema.sql"
MIGRAZIONE = RADICE / "db" / "migrations" / "013-eb-chiave-per-conto.sql"
ROLLBACK = MIGRAZIONE.parent / "rollback" / "013-eb-chiave-per-conto-rollback.sql"
# un DB puo' avere la 014 (monitor) prima della 013: quello di prova e' cosi'
MIGRAZIONE_014 = MIGRAZIONE.parent / "014-monitor.sql"

pytestmark = pytest.mark.skipif(not DSN, reason="PG_TEST_ADMIN_DSN non impostata: "
                                "prova su Postgres non eseguita qui")

OGGI = date(2026, 10, 1)

# Righe nel formato di PRIMA della 013. La gamba USD del giroconto manca (era stata scartata
# dall'upsert con la chiave globale): è quella che deve rientrare dopo la migrazione.
VECCHIO = """
INSERT INTO accounts (source, name, currency, institution) VALUES
  ('enablebanking', 'h-eur', 'EUR', 'Revolut'),
  ('enablebanking', 'h-usd', 'USD', 'Revolut'),
  ('enablebanking', 'pp:EUR', 'EUR', 'PayPal'),
  ('ibkr', 'U1234567', 'EUR', 'IBKR');
INSERT INTO transactions (account_id, date, amount, currency, raw_ref, base_currency) VALUES
  ((SELECT id FROM accounts WHERE name = 'h-eur'), '2026-09-30', -100, 'EUR', 'eb:giro-1', 'EUR'),
  ((SELECT id FROM accounts WHERE name = 'h-eur'), '2026-09-29', -5, 'EUR', 'eb:caffe-1', 'EUR'),
  ((SELECT id FROM accounts WHERE name = 'h-eur'), '2024-01-01', -7, 'EUR', 'revcsv:abc', 'EUR'),
  ((SELECT id FROM accounts WHERE name = 'pp:EUR'), '2026-09-28', -9, 'EUR', 'eb:pp-1', 'EUR'),
  ((SELECT id FROM accounts WHERE name = 'U1234567'), '2026-09-01', 300, 'EUR', 'ibkr:777', 'EUR');
INSERT INTO paypal_movimenti (raw_ref, account_id, date, amount, currency) VALUES
  ('eb:pp-1', (SELECT id FROM accounts WHERE name = 'pp:EUR'), '2026-09-28', -9, 'EUR'),
  ('eb:pp-2', (SELECT id FROM accounts WHERE name = 'pp:EUR'), '2026-09-27', -3, 'EUR');
"""

ATTESE = {
    "eb:h-eur:giro-1", "eb:h-eur:caffe-1", "revcsv:abc", "eb:pp:pp-1", "ibkr:777",
}


@pytest.fixture()
def db_usa_e_getta():
    psycopg = pytest.importorskip("psycopg")
    nome = f"test_migr013_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(DSN, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{nome}"')
    dsn_db = DSN.rsplit("/", 1)[0] + "/" + nome
    try:
        with psycopg.connect(dsn_db, autocommit=True) as c:
            c.execute(SCHEMA.read_text(encoding="utf-8"))
            c.execute(MIGRAZIONE_014.read_text(encoding="utf-8"))  # idempotente
            c.execute(VECCHIO)
        yield dsn_db
    finally:
        with psycopg.connect(DSN, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{nome}"')


def _tx(ref, ind, amount, ccy):
    return {"entry_reference": ref, "status": "BOOK", "credit_debit_indicator": ind,
            "transaction_amount": {"amount": amount, "currency": ccy},
            "booking_date": "2026-09-30"}


def _ingest_revolut() -> NormalizedData:
    data = NormalizedData(fetch_date=OGGI)
    for hash_, ccy, txs in (
        ("h-eur", "EUR", [_tx("giro-1", "DBIT", "100", "EUR"), _tx("caffe-1", "DBIT", "5", "EUR")]),
        ("h-usd", "USD", [_tx("giro-1", "CRDT", "110", "USD")]),
    ):
        aggiungi_conto(data, normalize_conto({"identification_hash": hash_, "currency": ccy},
                                             {"balances": []}, {"transactions": txs}, OGGI))
    return data


def test_migrazione_013_scrittore_e_rollback(db_usa_e_getta):
    psycopg = pytest.importorskip("psycopg")
    sql = MIGRAZIONE.read_text(encoding="utf-8")
    with psycopg.connect(db_usa_e_getta, autocommit=True) as c:
        # prima della migrazione lo scrittore nuovo si rifiuta e non scrive nulla
        with psycopg.connect(db_usa_e_getta) as w, pytest.raises(ChiaviNonMigrate):
            write_normalized(w, _ingest_revolut(), dialect=DIALECT_POSTGRES)
        assert c.execute("SELECT count(*) FROM transactions").fetchone()[0] == 5

        c.execute(sql)
        c.execute(sql)  # idempotente
        # la 013 non tocca le tabelle del monitor (014)
        assert c.execute("SELECT count(*) FROM job_runs").fetchone()[0] == 0
        assert {r[0] for r in c.execute("SELECT raw_ref FROM transactions")} == ATTESE
        assert {r[0] for r in c.execute("SELECT raw_ref FROM paypal_movimenti")} == {
            "eb:pp:pp-1", "eb:pp:pp-2"}

        # ingest col codice nuovo: nessun doppione, entra la gamba USD del giroconto
        for _ in range(2):
            with psycopg.connect(db_usa_e_getta) as w:
                write_normalized(w, _ingest_revolut(), dialect=DIALECT_POSTGRES)
        righe = c.execute(
            "SELECT a.name, t.amount FROM transactions t JOIN accounts a ON a.id = t.account_id "
            "WHERE t.raw_ref LIKE 'eb:h-%' ORDER BY 1, 2").fetchall()
        assert [(n, float(a)) for n, a in righe] == [
            ("h-eur", -100.0), ("h-eur", -5.0), ("h-usd", 110.0)]
        assert c.execute("SELECT count(*) FROM transactions").fetchone()[0] == 6

        # rollback: con le due gambe presenti collide -> errore, nulla cambia
        prima = sorted(r[0] for r in c.execute("SELECT raw_ref FROM transactions"))
        with pytest.raises(psycopg.errors.RaiseException, match="rollback 013"):
            c.execute(ROLLBACK.read_text(encoding="utf-8"))
        c.execute("ROLLBACK")
        assert sorted(r[0] for r in c.execute("SELECT raw_ref FROM transactions")) == prima

        # tolta la gamba nuova, il rollback riporta il formato vecchio
        c.execute("DELETE FROM transactions WHERE raw_ref = 'eb:h-usd:giro-1'")
        c.execute(ROLLBACK.read_text(encoding="utf-8"))
        assert {r[0] for r in c.execute("SELECT raw_ref FROM transactions")} == {
            "eb:giro-1", "eb:caffe-1", "revcsv:abc", "eb:pp-1", "ibkr:777"}
