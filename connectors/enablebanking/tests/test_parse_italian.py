"""Test del parser-fallback delle descrizioni Buddybank (formato bancario italiano).


Buddybank arriva da Enable Banking SENZA bank_transaction_code e SENZA
creditor/debtor.name, ma con descrizioni in formato UniCredit fisso e deterministico.
Si verifica che il parser:
- mappi il TIPO al codice canonico coerente con Revolut (CARD_PAYMENT/TRANSFER/FEE),
- estragga la controparte (esercente carta / beneficiario bonifico / versamento),
- NON inventi categorie su descrizioni non riconosciute,
- NON sovrascriva la categoria quando bank_transaction_code è presente (priorità EB,
  caso Revolut).

Stringhe d'esempio nel formato bancario, valori inventati.
"""

from __future__ import annotations

from connectors.enablebanking.normalize import (
    _category,
    _counterparty,
    _parse_italian_description,
    normalize_transactions,
)


def _bb_tx(description: str, indicator: str = "DBIT") -> dict:
    """Transazione Buddybank sintetica: descrizione in remittance_information, SENZA
    bank_transaction_code e SENZA creditor/debtor.name (come arriva da EB)."""
    return {
        "entry_reference": "ref-bb-0001",
        "transaction_amount": {"amount": "15.00", "currency": "EUR"},
        "credit_debit_indicator": indicator,
        "booking_date": "2026-06-14",
        "status": "BOOK",
        "creditor": {},
        "debtor": {},
        "remittance_information": [description],
    }


# --- pagamenti carta (negozio + online unificati in CARD_PAYMENT) -------------

def test_card_nfc_is_card_payment_with_merchant():
    desc = "PAGAMENTO APPLE PAY NFC del 14/06/2026 CARTA *0001 DI EUR 15,00 EXAMPLE BEACH BAR TOWN"
    cat, party = _parse_italian_description(desc, "DBIT")
    assert cat == "CARD_PAYMENT"
    assert party == "EXAMPLE BEACH BAR TOWN"


def test_card_ecommerce_is_card_payment_with_merchant():
    desc = "PAGAMENTO E-Commerce del 12/06/2026 CARTA *0001 DI EUR 30,80 PAYPAL *EXAMPLE MUSIC"
    cat, party = _parse_italian_description(desc, "DBIT")
    assert cat == "CARD_PAYMENT"
    assert party == "PAYPAL *EXAMPLE MUSIC"


def test_card_apple_pay_ecommerce_is_card_payment():
    desc = "PAGAMENTO APPLE PAY E-Commerce del 10/06/2026 CARTA *0001 DI EUR 9,99 SPOTIFY"
    cat, party = _parse_italian_description(desc, "DBIT")
    assert cat == "CARD_PAYMENT"
    assert party == "SPOTIFY"


def test_card_generic_payment_with_carta_and_di_eur():
    # generico "PAGAMENTO ... CARTA ... DI EUR ..." (non Apple Pay, non e-commerce)
    desc = "PAGAMENTO POS del 09/06/2026 CARTA *0001 DI EUR 42,50 SAMPLE DRINKS SEASIDE"
    cat, party = _parse_italian_description(desc, "DBIT")
    assert cat == "CARD_PAYMENT"
    assert party == "SAMPLE DRINKS SEASIDE"


def test_card_merchant_collapses_multiple_spaces():
    desc = "PAGAMENTO APPLE PAY NFC del 14/06/2026 CARTA *0001 DI EUR 15,00 NEGOZIO   CON   SPAZI"
    _, party = _parse_italian_description(desc, "DBIT")
    assert party == "NEGOZIO CON SPAZI"


def test_card_without_merchant_tail_is_none():
    # carta riconosciuta ma coda esercente vuota -> party None (non si inventa)
    desc = "PAGAMENTO APPLE PAY NFC del 14/06/2026 CARTA *0001 DI EUR 15,00 "
    cat, party = _parse_italian_description(desc, "DBIT")
    assert cat == "CARD_PAYMENT"
    assert party is None


def test_card_nfc_in_valuta_estera_estrae_esercente():
    # pagamento carta all'estero — la descrizione riporta
    # l'importo nella valuta ORIGINALE (es. CHF), non EUR. Stesso formato UniCredit
    # (spazi multipli), l'esercente segue l'importo come nel caso EUR.
    desc = ("PAGAMENTO APPLE PAY NFC del 20/05/2026 CARTA *0001    "
            "DI CHF           28,00 CAFE EXAMPLE SAMPLETOWN YY")
    cat, party = _parse_italian_description(desc, "DBIT")
    assert cat == "CARD_PAYMENT"
    assert party == "CAFE EXAMPLE SAMPLETOWN YY"


def test_card_generic_payment_with_carta_and_valuta_estera():
    # generico "PAGAMENTO ... CARTA ... DI <VALUTA> ..." con valuta non-EUR
    desc = "PAGAMENTO POS del 09/06/2026 CARTA *0001 DI USD 42,50 COFFEE HOUSE NYC"
    cat, party = _parse_italian_description(desc, "DBIT")
    assert cat == "CARD_PAYMENT"
    assert party == "COFFEE HOUSE NYC"


def test_card_valuta_estera_senza_coda_esercente():
    # valuta estera riconosciuta ma coda vuota -> CARD_PAYMENT, party None
    desc = "PAGAMENTO APPLE PAY NFC del 20/05/2026 CARTA *0001 DI CHF 13,00 "
    cat, party = _parse_italian_description(desc, "DBIT")
    assert cat == "CARD_PAYMENT"
    assert party is None


# --- bonifici -----------------------------------------------------------------

def test_outgoing_transfer_is_transfer_with_beneficiary():
    # beneficiario dopo " A " con DOPPIO spazio (formato bancario)
    desc = "DISPOSIZIONE DI BONIFICO BONIFICO SEPA A  INTERACTIVE BROKERS IRELAND LIMITED"
    cat, party = _parse_italian_description(desc, "DBIT")
    assert cat == "TRANSFER"
    assert party == "INTERACTIVE BROKERS IRELAND LIMITED"


def test_incoming_transfer_uses_name_after_da():
    desc = "ORDINE DI BONIFICO BONIFICO SEPA DA  MARIO ROSSI"
    cat, party = _parse_italian_description(desc, "CRDT")
    assert cat == "TRANSFER"
    assert party == "MARIO ROSSI"


def test_incoming_transfer_a_vostro_favore():
    desc = "BONIFICO A VOSTRO FAVORE DA  AZIENDA SRL"
    cat, party = _parse_italian_description(desc, "CRDT")
    assert cat == "TRANSFER"
    assert party == "AZIENDA SRL"


def test_atm_deposit_is_versamento_contante():
    desc = "VERSAMENTO CONTANTE ATM del 05/06/2026"
    cat, party = _parse_italian_description(desc, "CRDT")
    assert party == "Versamento contante"


# --- imposte e commissioni -> FEE ---------------------------------------------

def test_imposta_bollo_is_fee():
    desc = "IMPOSTA BOLLO CONTO CORRENTE DPR642"
    cat, party = _parse_italian_description(desc, "DBIT")
    assert cat == "FEE"
    assert party is None


def test_commissioni_is_fee():
    desc = "COMMISSIONI - PROVVIGIONI - SPESE"
    cat, party = _parse_italian_description(desc, "DBIT")
    assert cat == "FEE"
    assert party is None


# --- descrizione non riconosciuta -> nessuna invenzione ------------------

def test_unknown_description_returns_none_none():
    cat, party = _parse_italian_description("QUALCOSA DI NON PREVISTO XYZ", "DBIT")
    assert cat is None
    assert party is None


def test_empty_description_returns_none_none():
    assert _parse_italian_description(None, "DBIT") == (None, None)
    assert _parse_italian_description("", "DBIT") == (None, None)
    assert _parse_italian_description("   ", "DBIT") == (None, None)


# --- wiring _category / _counterparty: fallback solo se manca il campo EB ------

def test_category_fallback_used_when_no_bank_transaction_code():
    tx = _bb_tx("PAGAMENTO APPLE PAY NFC del 14/06/2026 CARTA *0001 DI EUR 15,00 EXAMPLE BEACH BAR TOWN")
    assert _category(tx, "DBIT") == "CARD_PAYMENT"


def test_counterparty_fallback_used_when_no_creditor_name():
    tx = _bb_tx("PAGAMENTO APPLE PAY NFC del 14/06/2026 CARTA *0001 DI EUR 15,00 EXAMPLE BEACH BAR TOWN")
    assert _counterparty(tx, "DBIT") == "EXAMPLE BEACH BAR TOWN"


def test_bank_transaction_code_has_priority_over_italian_parser():
    """Revolut espone bank_transaction_code: la categoria strutturata NON viene
    sovrascritta dal parser italiano (priorità EB, anche se la descrizione fosse
    in formato italiano)."""
    tx = _bb_tx("PAGAMENTO APPLE PAY NFC del 14/06/2026 CARTA *0001 DI EUR 15,00 EXAMPLE BEACH BAR TOWN")
    tx["bank_transaction_code"] = {"code": "PMNT", "sub_code": "CCRD", "description": "Acquisto POS"}
    # la categoria resta quella EB strutturata, NON "CARD_PAYMENT" dal parser
    assert _category(tx, "DBIT") == "Acquisto POS"


def test_creditor_name_has_priority_over_italian_parser():
    """Se EB espone creditor.name, vince sulla controparte estratta dalla descrizione."""
    tx = _bb_tx("PAGAMENTO APPLE PAY NFC del 14/06/2026 CARTA *0001 DI EUR 15,00 EXAMPLE BEACH BAR TOWN")
    tx["creditor"] = {"name": "Nome Strutturato EB"}
    assert _counterparty(tx, "DBIT") == "Nome Strutturato EB"


# --- integrazione end-to-end via normalize_transactions -----------------------

def test_normalize_transactions_applies_italian_fallback():
    payload = {"transactions": [
        _bb_tx("PAGAMENTO APPLE PAY NFC del 14/06/2026 CARTA *0001 DI EUR 15,00 EXAMPLE BEACH BAR TOWN"),
    ]}
    txs, _, _ = normalize_transactions(payload, "hash-bb-0003")
    assert len(txs) == 1
    assert txs[0].category == "CARD_PAYMENT"
    assert txs[0].counterparty == "EXAMPLE BEACH BAR TOWN"
