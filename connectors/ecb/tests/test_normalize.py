"""Test di normalize() del connettore FX BCE (parse XML -> righe FxRow)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from connectors.ecb.normalize import normalize, EUR


def _rate(rows, currency, when):
    for r in rows:
        if r.currency == currency and r.date == when:
            return r.rate_to_eur
    return None


def test_parsing_single_quotes_daily(ecb_daily_xml):
    """Il feed daily usa apici SINGOLI: ElementTree li gestisce."""
    data = normalize(ecb_daily_xml, currencies=("USD", "CHF", "JPY", "MXN"))
    assert data.days == 1
    d = date(2026, 6, 26)
    assert _rate(data.rows, "USD", d) == Decimal("1.1401")
    assert _rate(data.rows, "CHF", d) == Decimal("0.9218")
    assert _rate(data.rows, "JPY", d) == Decimal("184.3")
    assert _rate(data.rows, "MXN", d) == Decimal("19.9695")


def test_parsing_double_quotes_hist(ecb_hist_xml):
    """Il feed storico usa apici DOPPI: stesso parser, nessun problema."""
    data = normalize(ecb_hist_xml, currencies=("USD", "CHF"))
    assert data.days == 3
    assert _rate(data.rows, "USD", date(2026, 6, 19)) == Decimal("1.2000")
    assert _rate(data.rows, "USD", date(2026, 6, 23)) == Decimal("1.1340")


def test_currency_filter_excludes_others(ecb_daily_xml):
    """Con il filtro valute, GBP (non richiesta) NON deve comparire."""
    data = normalize(ecb_daily_xml, currencies=("USD", "CHF"))
    currencies = {r.currency for r in data.rows}
    assert "GBP" not in currencies
    assert "JPY" not in currencies  # non richiesta
    assert {"USD", "CHF", EUR} <= currencies


def test_eur_added_at_one(ecb_daily_xml):
    """EUR non è nel feed BCE: il connettore lo aggiunge a 1.0 per ogni giornata."""
    data = normalize(ecb_daily_xml, currencies=("USD",), include_eur=True)
    assert _rate(data.rows, EUR, date(2026, 6, 26)) == Decimal("1.0")


def test_eur_can_be_omitted(ecb_daily_xml):
    data = normalize(ecb_daily_xml, currencies=("USD",), include_eur=False)
    assert all(r.currency != EUR for r in data.rows)


def test_no_filter_keeps_all_currencies(ecb_daily_xml):
    """Senza filtro, tutte le valute del feed sono tenute (qui anche GBP)."""
    data = normalize(ecb_daily_xml, currencies=None)
    currencies = {r.currency for r in data.rows}
    assert "GBP" in currencies
    assert "USD" in currencies
