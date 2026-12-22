"""Test delle funzioni pure di normalize() del connettore Enable Banking.

Verifica: segno DBIT/CRDT, raw_ref = entry_reference, vincolo FX (EUR vs altra valuta),
controparte (creditor/debtor secondo segno), descrizione (join remittance), esclusione
delle pending e delle righe senza entry_reference, scelta del balance_type corrente.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from connectors.enablebanking.normalize import (
    BalanceRow,
    institution_from_details,
    normalize_account_details,
    normalize_balances,
    normalize_transactions,
    preferred_balance,
)


# --- account details ---------------------------------------------------------

def test_account_uses_identification_hash_as_stable_key(eur_details):
    acc = normalize_account_details(eur_details)
    assert acc is not None
    # l'identità stabile è l'hash, NON l'uid effimero
    assert acc.identification_hash == "hash-eur-stable-0001"
    assert acc.currency == "EUR"
    assert acc.institution == "Revolut"


def test_account_without_hash_is_none():
    assert normalize_account_details({"uid": "x", "currency": "EUR"}) is None


def test_institution_from_details_buddybank_by_bic():
    # Buddy Bank = UniCredit -> bic_fi UNCRITMM...
    assert institution_from_details({"account_servicer": {"bic_fi": "UNCRITMMXXX"}}) == "Buddy Bank"


def test_institution_from_details_none_without_servicer():
    # Revolut spesso non espone il servicer -> None (il chiamante usa il default)
    assert institution_from_details({"account_servicer": None}) is None
    assert institution_from_details({}) is None


def test_account_details_institution_buddybank():
    acc = normalize_account_details({
        "identification_hash": "hash-bb", "currency": "EUR", "name": "X",
        "account_servicer": {"bic_fi": "UNCRITMMXXX"}})
    assert acc.institution == "Buddy Bank"


def test_account_details_institution_defaults_revolut():
    acc = normalize_account_details({
        "identification_hash": "hash-rev", "currency": "EUR", "name": "X",
        "account_servicer": None})
    assert acc.institution == "Revolut"


# --- transactions: segno, raw_ref, FX ----------------------------------------

def test_dbit_is_negative_crdt_is_positive(eur_transactions):
    txs, _, _ = normalize_transactions(eur_transactions, "hash-eur-stable-0001")
    by_ref = {t.raw_ref: t for t in txs}
    # DBIT -> uscita negativa
    assert by_ref["eb:hash-eur-stable-0001:ref-eur-0001"].amount == Decimal("-42.90")
    assert by_ref["eb:hash-eur-stable-0001:ref-eur-0001"].category == "Acquisto POS"
    # CRDT -> entrata positiva
    assert by_ref["eb:hash-eur-stable-0001:ref-eur-0002"].amount == Decimal("2000.00")


def test_raw_ref_is_entry_reference(eur_transactions):
    txs, _, _ = normalize_transactions(eur_transactions, "hash-eur-stable-0001")
    refs = {t.raw_ref for t in txs}
    assert "eb:hash-eur-stable-0001:ref-eur-0001" in refs
    assert "eb:hash-eur-stable-0001:ref-eur-0002" in refs


def test_eur_amount_base_equals_amount_fx_one(eur_transactions):
    txs, _, _ = normalize_transactions(eur_transactions, "hash-eur-stable-0001")
    t = next(t for t in txs if t.raw_ref == "eb:hash-eur-stable-0001:ref-eur-0002")
    # EUR: amount_base = amount, fx_rate = 1.0
    assert t.amount_base == Decimal("2000.00")
    assert t.fx_rate == Decimal("1.0")


def test_non_eur_amount_base_is_none(usd_transactions):
    """Vincolo FX EB-FX: USD != EUR -> NON inventiamo un tasso (base e fx None)."""
    txs, _, _ = normalize_transactions(usd_transactions, "hash-usd-stable-0002")
    t = txs[0]
    assert t.currency == "USD"
    assert t.amount == Decimal("-75.00")   # DBIT
    assert t.amount_base is None
    assert t.fx_rate is None


def test_pending_and_invalid_are_excluded(eur_transactions):
    txs, n_pending, n_invalid = normalize_transactions(eur_transactions, "hash-eur-stable-0001")
    # 2 BOOK valide; 1 pending (PDNG) saltata; 1 senza entry_reference saltata
    assert len(txs) == 2
    assert n_pending == 1
    assert n_invalid == 1
    assert all("pending" not in t.raw_ref for t in txs)


def test_counterparty_creditor_for_dbit_debtor_for_crdt(eur_transactions):
    txs, _, _ = normalize_transactions(eur_transactions, "hash-eur-stable-0001")
    by_ref = {t.raw_ref: t for t in txs}
    # DBIT (uscita) -> controparte = creditor
    assert by_ref["eb:hash-eur-stable-0001:ref-eur-0001"].counterparty == "Supermercato Esselunga"
    # CRDT (entrata) -> controparte = debtor
    assert by_ref["eb:hash-eur-stable-0001:ref-eur-0002"].counterparty == "Datore Lavoro SRL"


def test_remittance_information_joined(eur_transactions):
    txs, _, _ = normalize_transactions(eur_transactions, "hash-eur-stable-0001")
    t = next(t for t in txs if t.raw_ref == "eb:hash-eur-stable-0001:ref-eur-0001")
    assert t.description == "Pagamento carta POS 1234"


def test_booking_date_parsed(eur_transactions):
    txs, _, _ = normalize_transactions(eur_transactions, "hash-eur-stable-0001")
    t = next(t for t in txs if t.raw_ref == "eb:hash-eur-stable-0001:ref-eur-0002")
    assert t.date == date(2026, 6, 1)


# --- balances ----------------------------------------------------------------

def test_balances_parsed_all_types(eur_balances):
    rows = normalize_balances(eur_balances, "hash-eur-stable-0001")
    # entrambi i balance_type vengono normalizzati (la scelta avviene a valle)
    assert len(rows) == 2
    types = {r.balance_type for r in rows}
    assert types == {"ITAV", "CLBD"}


def test_preferred_balance_picks_clbd(eur_balances):
    rows = normalize_balances(eur_balances, "hash-eur-stable-0001")
    chosen = preferred_balance(rows)
    # CLBD (closing booked) ha priorità su ITAV come "saldo corrente"
    assert chosen.balance_type == "CLBD"
    assert chosen.balance == Decimal("1450.50")
    assert chosen.as_of_date == date(2026, 6, 25)


def test_preferred_balance_falls_back_to_itav(usd_balances):
    rows = normalize_balances(usd_balances, "hash-usd-stable-0002")
    chosen = preferred_balance(rows)
    # solo ITAV disponibile -> viene scelto come fallback
    assert chosen.balance_type == "ITAV"
    assert chosen.balance == Decimal("300.00")


# --- balances senza data (es. Buddy Bank: XPCD senza reference_date) ----------

def test_balance_without_reference_date_uses_fallback():
    """Buddy Bank espone saldi XPCD con reference_date=null: con as_of_fallback
    (la data del fetch) il saldo NON va perso, viene datato col fallback."""
    payload = {"balances": [
        {"name": "Expected balance", "balance_type": "XPCD",
         "balance_amount": {"currency": "EUR", "amount": "1000.0"},
         "reference_date": None, "last_change_date_time": None},
    ]}
    rows = normalize_balances(payload, "hash-bb-0003", as_of_fallback=date(2026, 6, 28))
    assert len(rows) == 1
    assert rows[0].balance == Decimal("1000.0")
    assert rows[0].balance_type == "XPCD"
    assert rows[0].currency == "EUR"
    assert rows[0].as_of_date == date(2026, 6, 28)


def test_balance_without_date_and_no_fallback_is_skipped():
    """Senza data E senza fallback (contesto di solo-parsing): il saldo resta
    scartato — comportamento storico preservato, non si datano saldi a caso."""
    payload = {"balances": [
        {"balance_type": "XPCD",
         "balance_amount": {"currency": "EUR", "amount": "1000.0"},
         "reference_date": None},
    ]}
    rows = normalize_balances(payload, "hash-bb-0003")  # nessun fallback
    assert rows == []


def test_preferred_balance_duplicate_type_keeps_minimum_disponibile():
    """Buddy Bank ritorna due XPCD indistinguibili (Disponibile 1000 + Contabile
    1200.00): si tiene il MINIMO = Disponibile, a prescindere dall'ordine."""
    rows = [
        BalanceRow("hash-bb", Decimal("1200.00"), "EUR", date(2026, 6, 28), "XPCD"),
        BalanceRow("hash-bb", Decimal("1000.00"), "EUR", date(2026, 6, 28), "XPCD"),
    ]
    assert preferred_balance(rows).balance == Decimal("1000.00")
    # ordine invertito -> stesso risultato (robusto all'ordine di EB)
    assert preferred_balance(list(reversed(rows))).balance == Decimal("1000.00")
