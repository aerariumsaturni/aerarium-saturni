"""i movimenti dei conti PayPal vanno nell'ANTICAMERA, mai in transactions.

Client EB finto (nessuna chiamata), fixture SINTETICHE. Si verifica: 0 righe PayPal in
`transactions`, N in `paypal_movimenti` (`in_attesa`), CNCL/RJCT scartati, Revolut/Buddy
invariati, upsert ripetuto che non tocca `stato`; migrazione 012 e schema SQLite allineati.
"""

from __future__ import annotations

import re
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from core import clock
from connectors.enablebanking.db import DIALECT_SQLITE, write_normalized
from connectors.enablebanking.run import _fetch_accounts
from connectors.enablebanking.tests import paypal_fixture as pp
from connectors.enablebanking.tests.conftest import (
    ACCOUNT_EUR_BALANCES,
    ACCOUNT_EUR_DETAILS,
    ACCOUNT_EUR_TRANSACTIONS,
)
from connectors.enablebanking.tests.test_fetch_isolation import FakeClient, FakeResp

RADICE = Path(__file__).resolve().parents[3]
SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"
MIGRAZIONE = RADICE / "db" / "migrations" / "012-paypal-anticamera.sql"
sqlite3.register_adapter(Decimal, str)


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _client() -> FakeClient:
    return FakeClient({
        "pp": {"details": FakeResp(200, pp.details()),
               "balances": FakeResp(200, pp.balances()),
               "transactions": FakeResp(200, pp.transactions())},
        "rev": {"details": FakeResp(200, dict(ACCOUNT_EUR_DETAILS)),
                "balances": FakeResp(200, ACCOUNT_EUR_BALANCES),
                "transactions": FakeResp(200, ACCOUNT_EUR_TRANSACTIONS)},
    })


def _ingest(conn):
    data = _fetch_accounts(_client(), ["rev", "pp"])
    write_normalized(conn, data, dialect=DIALECT_SQLITE)
    return data


def test_movimenti_paypal_solo_in_anticamera(conn):
    _ingest(conn)
    n_tx_paypal = conn.execute(
        "SELECT count(*) FROM transactions t JOIN accounts a ON a.id = t.account_id "
        "WHERE a.institution = 'PayPal'").fetchone()[0]
    assert n_tx_paypal == 0
    righe = conn.execute(
        "SELECT p.raw_ref, p.stato, a.currency, p.currency, p.amount, p.bank_transaction_code "
        "FROM paypal_movimenti p JOIN accounts a ON a.id = p.account_id ORDER BY p.raw_ref"
    ).fetchall()
    # 5 BOOK; CNCL e RJCT scartati
    assert [r[0] for r in righe] == [f"eb:hash-paypal-sintetico-0001:PPREF000000000{i}" for i in range(1, 6)]
    assert {r[1] for r in righe} == {"in_attesa"}
    assert all(r[2] == r[3] for r in righe)                 # sul sottoconto della sua valuta
    assert float(righe[0][4]) == pytest.approx(-10.0)        # DBIT con segno
    assert righe[0][5] == "PAYMENT/PAYMENT"


def test_revolut_invariato(conn):
    _ingest(conn)
    refs = {r[0] for r in conn.execute("SELECT raw_ref FROM transactions")}
    assert refs == {"eb:hash-eur-stable-0001:ref-eur-0001", "eb:hash-eur-stable-0001:ref-eur-0002"}


def test_upsert_ripetuto_non_tocca_lo_stato(conn):
    _ingest(conn)
    conn.execute("UPDATE paypal_movimenti SET stato = 'carta', metodo = 'esatto' "
                 "WHERE raw_ref = 'eb:hash-paypal-sintetico-0001:PPREF0000000001'")
    conn.commit()
    _ingest(conn)
    assert conn.execute("SELECT count(*) FROM paypal_movimenti").fetchone()[0] == 5
    stato = conn.execute("SELECT stato, metodo FROM paypal_movimenti "
                         "WHERE raw_ref = 'eb:hash-paypal-sintetico-0001:PPREF0000000001'").fetchone()
    assert stato == ("carta", "esatto")


def test_ultimo_fetch_registrato_per_ogni_conto(conn):
    _ingest(conn)
    giorni = {r[0] for r in conn.execute("SELECT ultimo_fetch FROM accounts")}
    assert giorni == {clock.today().isoformat()}


def _colonne_create(testo: str, tabella: str) -> list[str]:
    m = re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?{tabella} \((.*?)\n\);", testo, re.S)
    assert m, tabella
    out = []
    for riga in m.group(1).splitlines():
        riga = riga.strip()
        if not riga or riga.startswith("--") or riga.startswith("CHECK"):
            continue
        out.append(riga.split()[0])
    return out


@pytest.mark.parametrize("tabella", ["paypal_movimenti", "paypal_apertura"])
def test_schema_sqlite_allineato_alla_migrazione_012(tabella):
    pg = _colonne_create(MIGRAZIONE.read_text(encoding="utf-8"), tabella)
    lite = _colonne_create(SCHEMA_SQLITE.read_text(encoding="utf-8"), tabella)
    assert pg == lite


def test_migrazione_012_idempotente_per_costruzione():
    testo = MIGRAZIONE.read_text(encoding="utf-8")
    for riga in testo.splitlines():
        if re.match(r"^(CREATE TABLE|CREATE INDEX)", riga):
            assert "IF NOT EXISTS" in riga, riga
        if re.match(r"^ALTER TABLE", riga):
            assert "ADD COLUMN IF NOT EXISTS" in riga, riga
