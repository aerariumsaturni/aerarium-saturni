"""Test del parser dell'estratto conto Revolut per periodo (formato «account-statement»).

Formato (estratto «account-statement»): CSV con header
Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance.
Fixture SINTETICHE: nessun dato reale.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from connectors.revolutcsv.account_statement import (
    RAW_REF_PREFIX,
    map_type,
    parse_account_statement_text,
)

HEADER = "Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance\n"


def _csv(*righe: str) -> str:
    return HEADER + "".join(r + "\n" for r in righe)


def test_importo_netto_della_commissione_e_data_di_completamento():
    parsed = parse_account_statement_text(_csv(
        "Card Payment,Current,2026-04-08 20:00:00,2026-04-09 09:00:00,Bar Sport,-10.00,0.50,EUR,COMPLETED,89.50",
    ))
    [r] = parsed.rows
    # il saldo scende di Amount - Fee: l'importo del movimento è il netto
    assert r.tx.amount == Decimal("-10.50")
    assert r.tx.date == date(2026, 4, 9)          # data contabile = completamento
    assert r.started == date(2026, 4, 8)          # conservata per il confronto
    assert r.balance == Decimal("89.50")
    assert (r.product, r.tx.currency) == ("Current", "EUR")


def test_righe_non_completate_escluse_e_contate():
    parsed = parse_account_statement_text(_csv(
        "Card Payment,Current,2026-01-14 10:00:00,,Negozio,-20.00,0.00,EUR,REVERTED,",
        "Card Payment,Current,2026-01-15 10:00:00,,Negozio,-5.00,0.00,EUR,PENDING,",
        "Card Payment,Current,2026-01-15 11:00:00,2026-01-15 11:00:00,Negozio,-1.00,0.00,EUR,COMPLETED,99.00",
    ))
    assert len(parsed.rows) == 1
    assert parsed.skipped_states == {"REVERTED": 1, "PENDING": 1}


def test_header_inatteso_fallisce_in_modo_esplicito():
    with pytest.raises(ValueError):
        parse_account_statement_text("Date,Description,Amount\n2026-01-01,x,1\n")


def test_riga_malformata_contata_non_scritta():
    parsed = parse_account_statement_text(_csv(
        "Card Payment,Current,data-rotta,2026-01-15 11:00:00,Negozio,-1.00,0.00,EUR,COMPLETED,99.00",
        "Card Payment,Current,2026-01-15 11:00:00,2026-01-15 11:00:00,Negozio,abc,0.00,EUR,COMPLETED,99.00",
    ))
    assert parsed.rows == []
    assert parsed.invalid_rows == 2


@pytest.mark.parametrize("tipo, atteso", [
    ("Card Payment", "CARD_PAYMENT"),
    ("Card Refund", "CARD_REFUND"),
    ("Transfer", "TRANSFER"),
    ("Topup", "TOPUP"),
    ("Exchange", "EXCHANGE"),
    ("ATM", "ATM"),
    ("Charge", "FEE"),
    ("Qualcosa di nuovo", None),   # Non si inventa
])
def test_mappa_tipo_su_categorie_canoniche_eb(tipo, atteso):
    assert map_type(tipo) == atteso


def test_controparte_solo_per_i_pagamenti_con_carta():
    parsed = parse_account_statement_text(_csv(
        "Card Payment,Current,2026-02-01 10:00:00,2026-02-01 10:00:00,Supermercato,-3.00,0.00,EUR,COMPLETED,97.00",
        "Transfer,Current,2026-02-01 11:00:00,2026-02-01 11:00:00,Transfer to Persona,-7.00,0.00,EUR,COMPLETED,90.00",
    ))
    carta, bonifico = parsed.rows
    assert carta.tx.counterparty == "Supermercato"
    assert bonifico.tx.counterparty is None


def test_base_eur_solo_per_euro_le_altre_valute_restano_null():
    parsed = parse_account_statement_text(_csv(
        "Card Payment,Current,2026-02-01 10:00:00,2026-02-01 10:00:00,Shop,-3.00,0.00,EUR,COMPLETED,97.00",
        "Card Payment,Current,2026-02-01 10:00:00,2026-02-01 10:00:00,Shop,-3.00,0.00,USD,COMPLETED,97.00",
    ))
    eur, usd = parsed.rows
    assert (eur.tx.amount_base, eur.tx.fx_rate) == (Decimal("-3.00"), Decimal("1.0"))
    assert (usd.tx.amount_base, usd.tx.fx_rate) == (None, None)


def test_raw_ref_deterministico_e_distinto_per_righe_identiche():
    riga = "Transfer,Current,2026-03-01 10:00:00,2026-03-01 10:00:00,To pocket EUR X from EUR,-1.00,0.00,EUR,COMPLETED,50.00"
    a = parse_account_statement_text(_csv(riga, riga))
    b = parse_account_statement_text(_csv(riga, riga))
    refs_a = [r.tx.raw_ref for r in a.rows]
    assert refs_a == [r.tx.raw_ref for r in b.rows]
    assert len(set(refs_a)) == 2
    assert all(ref.startswith(RAW_REF_PREFIX) for ref in refs_a)
    # prefisso distinto dal consolidato: le due fonti restano riconoscibili
    assert RAW_REF_PREFIX != "revcsv:"


def test_prodotto_savings_parsato_ma_marcato():
    parsed = parse_account_statement_text(_csv(
        "Transfer,Savings,2026-03-01 10:00:00,2026-03-01 10:00:00,To pocket EUR X from EUR,1.00,0.00,EUR,COMPLETED,51.00",
    ))
    [r] = parsed.rows
    assert r.product == "Savings"
