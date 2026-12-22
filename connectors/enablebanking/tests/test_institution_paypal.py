"""PayPal riconosciuto PRIMA del ripiego su «Revolut»."""

from __future__ import annotations

from connectors.enablebanking.normalize import (
    INSTITUTION_DEFAULT,
    institution_from_details,
    normalize_account_details,
)
from connectors.enablebanking.tests import paypal_fixture as pp


def test_details_paypal_senza_servicer_diventa_paypal():
    acc = normalize_account_details(pp.details())
    assert acc is not None
    assert acc.institution == "PayPal"


def test_paypal_riconosciuto_dal_bic_pplx():
    d = {"identification_hash": "h", "currency": "EUR", "account_servicer": {"bic_fi": "PPLXLULL"}}
    assert institution_from_details(d) == "PayPal"


def test_revolut_senza_bic_resta_revolut():
    d = {"identification_hash": "h", "currency": "EUR", "product": "Revolut Personal"}
    assert institution_from_details(d) is None
    assert normalize_account_details(d).institution == INSTITUTION_DEFAULT == "Revolut"


def test_buddy_uncrit_resta_buddy_bank():
    d = {"identification_hash": "h", "currency": "EUR",
         "account_servicer": {"bic_fi": "UNCRITMMXXX"}}
    assert normalize_account_details(d).institution == "Buddy Bank"


def test_product_paypal_minuscolo_o_con_spazi():
    d = {"identification_hash": "h", "currency": "XXX", "product": "  paypal_business_account "}
    assert institution_from_details(d) == "PayPal"
