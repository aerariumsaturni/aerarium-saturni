"""Test della finestra storico transazioni.

Causa: Buddy Bank/UniCredit applica in modo
stretto il limite PSD2 dei 90 giorni e rifiuta con HTTP 422 ("WRONG_TRANSACTIONS_PERIOD")
qualunque richiesta di transazioni il cui periodo sfori i 90 giorni. Il connettore
chiedeva le transazioni SENZA date_from -> periodo out of bound -> 422.

Invariante difeso qui: il connettore chiede sempre un date_from esplicito con una
finestra <= 90 giorni (massimo sicuro: 89gg OK, 90gg -> 422).
"""

from __future__ import annotations

from datetime import date

from connectors.enablebanking.run import _transactions_params, _tx_history_days


def test_transactions_params_ha_date_from():
    params = _transactions_params(date(2026, 6, 29))
    assert "date_from" in params


def test_date_from_e_oggi_meno_finestra():
    # default 89 giorni: 2026-06-29 - 89gg = 2026-04-01
    params = _transactions_params(date(2026, 6, 29))
    assert params["date_from"] == "2026-04-01"


def test_finestra_entro_il_limite_psd2_di_90_giorni():
    # Guard di regressione: se qualcuno alza la finestra a >=90gg, Buddy Bank torna 422.
    today = date(2026, 6, 29)
    params = _transactions_params(today)
    span = (today - date.fromisoformat(params["date_from"])).days
    assert span <= 89, f"finestra {span}gg: deve restare <=89 (90 -> HTTP 422 su Buddy Bank)"


def test_default_history_days_sicuro():
    # Il default deve essere <=89 (margine di 1g sotto il bound dei 90gg).
    assert _tx_history_days() <= 89
