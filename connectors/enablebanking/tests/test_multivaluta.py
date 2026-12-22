"""un conto EB multivaluta (`XXX`) si scompone in un conto per valuta.

Fixture SINTETICHE (`paypal_fixture`): conto PayPal `XXX` con saldi XPCD senza data in EUR
e USD. Si verifica: 2 sottoconti «PayPal» (`<hash>:EUR`, `<hash>:USD`), saldi e movimenti
sul sottoconto giusto, `base_currency = 'EUR'`, idempotenza (secondo run = conteggi e
checksum invariati), saldo 0 datato al fetch per la valuta scomparsa, e nessuna
scomposizione per un conto con valuta propria.
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.enablebanking.db import DIALECT_SQLITE, write_normalized
from connectors.enablebanking.normalize import (
    NormalizedData,
    aggiungi_conto,
    normalize_conto,
)
from connectors.enablebanking.tests import paypal_fixture as pp

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"
sqlite3.register_adapter(Decimal, str)

FETCH_1 = date(2026, 6, 10)
FETCH_2 = date(2026, 6, 11)
H = pp.HASH_PAYPAL


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _dati(details, balances, transactions, oggi) -> NormalizedData:
    data = NormalizedData()
    conto = normalize_conto(details, balances, transactions, oggi)
    assert conto is not None
    aggiungi_conto(data, conto)
    return data


def _checksum(conn) -> str:
    h = hashlib.md5()
    for tab, cols in (("accounts", "source, name, currency, institution"),
                      ("balances", "account_id, balance, currency, balance_base, as_of_date, "
                                   "base_currency"),
                      ("transactions", "account_id, date, amount, currency, raw_ref")):
        for r in conn.execute(f"SELECT {cols} FROM {tab} ORDER BY 1, 2, 3"):
            h.update(repr(r).encode())
    return h.hexdigest()


# --- normalize (puro) --------------------------------------------------------------

def test_conto_xxx_scomposto_in_due_sottoconti_paypal():
    conto = normalize_conto(pp.details(), pp.balances(), pp.transactions(), FETCH_1)
    nomi = {(a.identification_hash, a.currency, a.institution) for a in conto.accounts}
    assert nomi == {(f"{H}:EUR", "EUR", "PayPal"), (f"{H}:USD", "USD", "PayPal")}


def test_saldi_sul_sottoconto_della_loro_valuta_datati_al_fetch():
    conto = normalize_conto(pp.details(), pp.balances(), pp.transactions(), FETCH_1)
    per_conto = {(b.account_key, b.currency, b.as_of_date) for b in conto.balances}
    assert per_conto == {(f"{H}:EUR", "EUR", FETCH_1), (f"{H}:USD", "USD", FETCH_1)}


def test_movimenti_sul_sottoconto_della_loro_valuta():
    conto = normalize_conto(pp.details(), pp.balances(), pp.transactions(), FETCH_1)
    assert conto.transactions, "nessun movimento normalizzato"
    for t in conto.transactions:
        assert t.account_key == f"{H}:{t.currency}"
    # CNCL e RJCT scartati come per ogni conto EB (solo BOOK)
    assert {t.raw_ref for t in conto.transactions} == {
        "eb:hash-paypal-sintetico-0001:PPREF0000000001", "eb:hash-paypal-sintetico-0001:PPREF0000000002", "eb:hash-paypal-sintetico-0001:PPREF0000000003",
        "eb:hash-paypal-sintetico-0001:PPREF0000000004", "eb:hash-paypal-sintetico-0001:PPREF0000000005"}
    assert conto.n_pending == 2


def test_valuta_solo_nei_movimenti_crea_comunque_il_sottoconto():
    # saldi solo EUR, ma un movimento USD: il sottoconto USD esiste
    conto = normalize_conto(pp.details(), pp.balances(solo_eur=True), pp.transactions(), FETCH_1)
    assert {a.currency for a in conto.accounts} == {"EUR", "USD"}


def test_conto_con_valuta_propria_non_scomposto(eur_details, eur_balances, eur_transactions):
    conto = normalize_conto(eur_details, eur_balances, eur_transactions, FETCH_1)
    assert [a.identification_hash for a in conto.accounts] == ["hash-eur-stable-0001"]
    assert conto.multivaluta is None
    assert {t.account_key for t in conto.transactions} == {"hash-eur-stable-0001"}


# --- scrittura su DB ---------------------------------------------------------------

def test_scrittura_due_conti_paypal_con_saldi_a_base_eur(conn):
    write_normalized(conn, _dati(pp.details(), pp.balances(), pp.transactions(), FETCH_1),
                     dialect=DIALECT_SQLITE)
    conti = conn.execute(
        "SELECT name, currency, institution FROM accounts ORDER BY name").fetchall()
    assert conti == [(f"{H}:EUR", "EUR", "PayPal"), (f"{H}:USD", "USD", "PayPal")]
    saldi = conn.execute(
        "SELECT a.currency, b.currency, b.as_of_date, b.base_currency FROM balances b "
        "JOIN accounts a ON a.id = b.account_id ORDER BY 1").fetchall()
    assert saldi == [("EUR", "EUR", "2026-06-10", "EUR"), ("USD", "USD", "2026-06-10", "EUR")]


def test_secondo_run_idempotente(conn):
    dati = _dati(pp.details(), pp.balances(), pp.transactions(), FETCH_1)
    write_normalized(conn, dati, dialect=DIALECT_SQLITE)
    prima = _checksum(conn)
    conteggi = [conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ("accounts", "balances", "transactions")]
    write_normalized(conn, _dati(pp.details(), pp.balances(), pp.transactions(), FETCH_1),
                     dialect=DIALECT_SQLITE)
    assert _checksum(conn) == prima
    assert [conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("accounts", "balances", "transactions")] == conteggi


def test_valuta_scomparsa_saldo_zero_datato_al_fetch(conn):
    write_normalized(conn, _dati(pp.details(), pp.balances(), pp.transactions(), FETCH_1),
                     dialect=DIALECT_SQLITE)
    # fetch successivo: PayPal non dichiara più il saldo USD
    write_normalized(conn, _dati(pp.details(), pp.balances(solo_eur=True),
                                 {"transactions": []}, FETCH_2), dialect=DIALECT_SQLITE)
    usd = conn.execute(
        "SELECT b.balance, b.as_of_date, b.base_currency FROM balances b "
        "JOIN accounts a ON a.id = b.account_id WHERE a.name = ? ORDER BY b.as_of_date DESC",
        (f"{H}:USD",)).fetchall()
    assert float(usd[0][0]) == 0.0 and usd[0][1] == "2026-06-11" and usd[0][2] == "EUR"
    # il saldo EUR del fetch 2 c'e' ed e' quello dichiarato
    eur = conn.execute(
        "SELECT b.balance FROM balances b JOIN accounts a ON a.id = b.account_id "
        "WHERE a.name = ? AND b.as_of_date = '2026-06-11'", (f"{H}:EUR",)).fetchone()
    assert float(eur[0]) == pytest.approx(120.0)


def test_valuta_scomparsa_non_tocca_altri_conti(conn, eur_details, eur_balances,
                                                eur_transactions):
    dati = _dati(pp.details(), pp.balances(solo_eur=True), {"transactions": []}, FETCH_1)
    aggiungi_conto(dati, normalize_conto(eur_details, eur_balances, eur_transactions, FETCH_1))
    write_normalized(conn, dati, dialect=DIALECT_SQLITE)
    zeri = conn.execute("SELECT count(*) FROM balances WHERE balance = 0").fetchone()[0]
    assert zeri == 0
