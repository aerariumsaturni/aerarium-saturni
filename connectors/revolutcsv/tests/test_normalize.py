"""Test del parsing dello statement consolidato Revolut (money/date/categorie/sezioni).

Tutti i casi di formato sono quelli del consolidato, con valori sintetici.
Niente rete, niente file esterni.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from connectors.revolutcsv.normalize import (
    RAW_REF_PREFIX,
    map_category,
    parse_date,
    parse_money,
    parse_statement_text,
)


# --- parse_money ----------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("€18.40", Decimal("18.40")),                    # EUR semplice
    ("-€43.15", Decimal("-43.15")),                  # EUR negativo
    ("€3,215.60", Decimal("3215.60")),               # migliaia con virgola
    ("$275.00 (€253.00)", Decimal("275.00")),        # USD + equivalente EUR ignorato
    ("-$1,230.00 (-€1,131.60)", Decimal("-1230.00")),  # USD negativo con migliaia
    ("-M$350.00 (-€16.60)", Decimal("-350.00")),      # MXN: meno PRIMA del simbolo
    ("M$4,120.00 (€196.20)", Decimal("4120.00")),    # MXN positivo con migliaia
    ("-2.50 CHF (-€2.61)", Decimal("-2.50")),        # CHF: valuta IN CODA
    ("350.00 CHF (€365.40)", Decimal("350.00")),
    ("¥15,300 (€93.40)", Decimal("15300")),         # JPY: senza decimali
    ("¥0 (-€0.31)", Decimal("0")),
    ("€0.00", Decimal("0.00")),
])
def test_parse_money(text, expected):
    assert parse_money(text) == expected


@pytest.mark.parametrize("bad", ["", "   ", "abc", None, "(€1.00)"])
def test_parse_money_invalid_raises(bad):
    with pytest.raises(ValueError):
        parse_money(bad)


# --- parse_date -----------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("Mar 18, 2024", date(2024, 3, 18)),
    ("Nov 3, 2025", date(2025, 11, 3)),
    ("Feb 9, 2026", date(2026, 2, 9)),
])
def test_parse_date(text, expected):
    assert parse_date(text) == expected


@pytest.mark.parametrize("bad", ["", "2024-07-24", "Luglio 24, 2024", "Total"])
def test_parse_date_invalid_raises(bad):
    with pytest.raises(ValueError):
        parse_date(bad)


# --- map_category --------------------------------------------

@pytest.mark.parametrize("category,description,expected", [
    ("Merchant", "Example Grocer", "CARD_PAYMENT"),
    ("Others", "To pocket EUR Trips from EUR", "TRANSFER"),
    ("Others", "From pocket EUR Trips to EUR", "TRANSFER"),
    ("Top up", "Apple Pay top-up by *1234", "TOPUP"),
    ("Exchange", "Exchanged to USD", "EXCHANGE"),
    ("Others", "Exchanged to EUR", "EXCHANGE"),
    ("ATM", "Cash withdrawal at Demo Post Office", "ATM"),
    ("Others", "Cash withdrawal at Enet", "ATM"),
    ("Fees", "Card Issuance Fee", "FEE"),
    ("Others", "Card Delivery Fee", "FEE"),
    # precedenza: il merchant 'ATM - Azienda Trasporti Esempio' resta CARD_PAYMENT
    ("Merchant", "ATM - Azienda Trasporti Esempio", "CARD_PAYMENT"),
    # 'Coffee' NON è una fee (parola intera, case-sensitive)
    ("Others", "Best Coffee Shop", None),
    # Nessuna invenzione -> None (ci pensa ai/categorize)
    ("Others", "Transfer to JANE EXAMPLE", None),
    ("Refund", "Example Shop Refund", None),
    ("Others", "Pocket Withdrawal", None),
])
def test_map_category(category, description, expected):
    assert map_category(category, description) == expected


# --- parse_statement (struttura sezioni/tabelle) -----------------------------------

def test_sections_and_counts(statement_csv):
    parsed = parse_statement_text(statement_csv)
    counts = {c: len(rows) for c, rows in parsed.rows_by_currency.items()}
    # EUR: 2 tabelle nella stessa sezione (4 + 2 righe); summary NON conteggiata
    assert counts == {"EUR": 6, "USD": 3, "CHF": 2, "MXN": 1}
    # pocket ignorato ma conteggiato
    assert parsed.ignored_sections == {"Gadget (EUR)": 1}
    assert parsed.invalid_rows == 0


def test_summary_section_produces_no_rows(statement_csv):
    # la parte summary contiene 'Personal Account (EUR)' ma senza tabella transazioni:
    # se venisse letta, EUR avrebbe più di 6 righe o righe non-data -> già coperto
    # da test_sections_and_counts; qui si verifica che nessuna riga abbia data assurda.
    parsed = parse_statement_text(statement_csv)
    for rows in parsed.rows_by_currency.values():
        for r in rows:
            assert date(2023, 1, 1) <= r.date <= date(2026, 12, 31)


def test_row_normalization_eur(statement_csv):
    rows = parse_statement_text(statement_csv).rows_by_currency["EUR"]
    merchant = rows[0]
    assert merchant.date == date(2026, 2, 9)
    assert merchant.amount == Decimal("-14.30")
    assert merchant.currency == "EUR"
    assert merchant.category == "CARD_PAYMENT"
    assert merchant.counterparty == "Example Grocer"      # counterparty solo per Merchant
    assert merchant.description == "Example Grocer"
    assert merchant.amount_base == Decimal("-14.30")   # EUR: base = nativo
    assert merchant.fx_rate == Decimal("1.0")
    pocket = rows[2]
    assert pocket.category == "TRANSFER"
    assert pocket.counterparty is None                 # non-Merchant: NULL


def test_row_normalization_non_eur_base_is_null(statement_csv):
    parsed = parse_statement_text(statement_csv)
    for ccy in ("USD", "CHF", "MXN"):
        for r in parsed.rows_by_currency[ccy]:
            assert r.amount_base is None    # conversione a valle: connectors.ecb.run
            assert r.fx_rate is None
    usd = parsed.rows_by_currency["USD"][1]
    assert usd.amount == Decimal("-40.00")  # nativo, parentesi EUR ignorata


def test_raw_ref_distinguishes_identical_same_day_rows(statement_csv):
    rows = parse_statement_text(statement_csv).rows_by_currency["EUR"]
    dup_a, dup_b = rows[0], rows[1]  # righe IDENTICHE stesso giorno
    assert (dup_a.date, dup_a.amount, dup_a.description) == \
           (dup_b.date, dup_b.amount, dup_b.description)
    assert dup_a.raw_ref != dup_b.raw_ref  # indice di occorrenza nel payload hash
    for r in rows:
        assert r.raw_ref.startswith(RAW_REF_PREFIX)
        assert len(r.raw_ref) == len(RAW_REF_PREFIX) + 24


def test_raw_ref_deterministic_across_parses(statement_csv):
    a = parse_statement_text(statement_csv)
    b = parse_statement_text(statement_csv)
    refs_a = [r.raw_ref for rows in a.rows_by_currency.values() for r in rows]
    refs_b = [r.raw_ref for rows in b.rows_by_currency.values() for r in rows]
    assert refs_a == refs_b
    assert len(refs_a) == len(set(refs_a))  # nessuna collisione interna
