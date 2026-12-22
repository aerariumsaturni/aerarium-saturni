"""Fixture SINTETICHE del conto PayPal via Enable Banking.

Stessa STRUTTURA delle risposte dell'API, contenuti INVENTATI:
- conto unico con `currency = XXX` (multivaluta), `product = PAYPAL_PREMIER_ACCOUNT`,
  `account_servicer` assente;
- saldi: uno per valuta, tutti `XPCD`, senza `reference_date` né `last_change_date_time`;
- movimenti: solo `transaction_date`, `creditor`/`debtor` con nome, nessuna
  `remittance_information`, codici PAYMENT/PAYMENT, PAYMENT/REFUND, MONEY_REQUEST;
  stati BOOK, CNCL, RJCT.
Nessun importo, nome, hash o riferimento reale.
"""

from __future__ import annotations

import copy

HASH_PAYPAL = "hash-paypal-sintetico-0001"

DETAILS = {
    "account_id": {"iban": None, "other": {"identification": "conto-finto", "scheme_name": "OTHR",
                                           "issuer": None}},
    "all_account_ids": None,
    "account_servicer": None,
    "name": "Titolare Finto",
    "details": None,
    "usage": None,
    "cash_account_type": "OTHR",
    "product": "PAYPAL_PREMIER_ACCOUNT",
    "currency": "XXX",
    "psu_status": None,
    "credit_limit": None,
    "postal_address": None,
    "uid": "uid-effimero-paypal-ZZZ",
    "identification_hash": HASH_PAYPAL,
    "identification_hashes": [HASH_PAYPAL],
}


def _saldo(valuta: str, importo: str) -> dict:
    return {"name": "Saldo", "balance_amount": {"currency": valuta, "amount": importo},
            "balance_type": "XPCD", "last_change_date_time": None, "reference_date": None,
            "last_committed_transaction": None}


BALANCES = {"balances": [_saldo("EUR", "120.00"), _saldo("USD", "15.00")]}
BALANCES_SOLO_EUR = {"balances": [_saldo("EUR", "120.00")]}


def tx(ref: str, importo: str, valuta: str, verso: str, giorno: str, *,
       stato: str = "BOOK", nome: str = "Negozio Finto", code: str = "PAYMENT",
       sub_code: str | None = "PAYMENT") -> dict:
    """Un movimento PayPal nella forma EB osservata (solo transaction_date)."""
    parte = {"name": nome, "postal_address": None, "organisation_id": None, "private_id": None,
             "contact_details": None}
    vuota = {"name": None, "postal_address": None, "organisation_id": None, "private_id": None,
             "contact_details": None}
    return {
        "entry_reference": ref,
        "merchant_category_code": None,
        "transaction_amount": {"currency": valuta, "amount": importo},
        "creditor": parte if verso == "DBIT" else vuota,
        "creditor_account": None, "creditor_agent": None,
        "debtor": parte if verso == "CRDT" else vuota,
        "debtor_account": None, "debtor_agent": None,
        "bank_transaction_code": {"description": None, "code": code, "sub_code": sub_code},
        "credit_debit_indicator": verso,
        "status": stato,
        "booking_date": None, "value_date": None,
        "transaction_date": giorno,
        "balance_after_transaction": None, "reference_number": None,
        "reference_number_schema": None, "remittance_information": [],
        "debtor_account_additional_identification": None,
        "creditor_account_additional_identification": None,
        "exchange_rate": None, "note": None, "transaction_id": None,
    }


TRANSACTIONS = {"transactions": [
    tx("PPREF0000000001", "10.00", "EUR", "DBIT", "2026-06-01"),
    tx("PPREF0000000002", "25.00", "EUR", "CRDT", "2026-06-03", nome="Amico Finto"),
    tx("PPREF0000000003", "7.50", "USD", "DBIT", "2026-06-05", nome="Shop Finto US"),
    tx("PPREF0000000004", "3.00", "EUR", "CRDT", "2026-06-06", code="PAYMENT", sub_code="REFUND"),
    tx("PPREF0000000005", "4.00", "EUR", "CRDT", "2026-06-07", code="MONEY_REQUEST", sub_code=None),
    tx("PPREF0000000006", "9.00", "EUR", "CRDT", "2026-06-08", stato="CNCL"),
    tx("PPREF0000000007", "5.00", "USD", "DBIT", "2026-06-09", stato="RJCT"),
]}


def details() -> dict:
    return copy.deepcopy(DETAILS)


def balances(solo_eur: bool = False) -> dict:
    return copy.deepcopy(BALANCES_SOLO_EUR if solo_eur else BALANCES)


def transactions() -> dict:
    return copy.deepcopy(TRANSACTIONS)
