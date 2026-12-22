"""Test del parser Alpian CSV su estratti SINTETICI (formato identico al reale)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from connectors.alpiancsv.normalize import (
    StatementParseError,
    counterparty_from,
    parse_statement_file,
    parse_statement_text,
)

from .conftest import BOM, HEADER, STATEMENT_1, STATEMENT_2


def test_bom_header_e_righe(write_csv):
    p = parse_statement_file(write_csv(STATEMENT_1))
    assert sorted(p.rows_by_currency) == ["CHF", "EUR"]
    assert len(p.rows_by_currency["CHF"]) == 8
    assert len(p.rows_by_currency["EUR"]) == 1
    assert p.unknown_types == {}
    assert not p.reversed_order


def test_segno_importi_e_valuta():
    chf = parse_statement_text(STATEMENT_1).rows_by_currency["CHF"]
    assert chf[0].amount == Decimal("4200")          # Credit -> entrata
    assert chf[1].amount == Decimal("-1450")         # Debit -> uscita
    assert chf[2].amount == Decimal("-23.8")
    assert all(r.currency == "CHF" for r in chf)
    assert chf[0].date == date(2026, 10, 7)


def test_saldo_di_chiusura_per_valuta():
    p = parse_statement_text(STATEMENT_1)
    assert p.balances["CHF"].balance == Decimal("3202.2")
    assert p.balances["CHF"].as_of_date == date(2026, 10, 16)
    assert p.balances["EUR"].balance == Decimal("2")
    assert p.balances["EUR"].as_of_date == date(2026, 10, 5)


def test_categoria_tecnica_e_controparte():
    chf = parse_statement_text(STATEMENT_1).rows_by_currency["CHF"]
    stip, affitto, grocer = chf[0], chf[1], chf[2]
    assert stip.category == "TRANSFER" and stip.counterparty == "Example Employer AG"
    assert affitto.category == "TRANSFER" and affitto.counterparty == "Example Landlord"
    assert grocer.category == "CARD_PAYMENT" and grocer.counterparty == "EXAMPLE GROCER"
    assert grocer.description == "EXAMPLE GROCER;SAMPLETOWN YY"
    credito = chf[5]
    assert credito.type == "Alpian Credit"
    assert credito.category is None and credito.counterparty is None
    assert credito.description == "Alpian Credit"     # Narrative vuota -> il Type


def test_narrative_con_virgola_tra_virgolette():
    chf = parse_statement_text(STATEMENT_1).rows_by_currency["CHF"]
    assert chf[6].counterparty == "SAMPLE SHOP, WITH COMMA"


def test_righe_identiche_hanno_raw_ref_distinti():
    chf = parse_statement_text(STATEMENT_1).rows_by_currency["CHF"]
    kiosk = [r for r in chf if r.counterparty == "SAMPLE KIOSK"]
    assert len(kiosk) == 2 and kiosk[0].raw_ref != kiosk[1].raw_ref
    refs = [r.raw_ref for r in chf]
    assert len(set(refs)) == len(refs)
    assert all(r.startswith("alpcsv:") for r in refs)


def test_raw_ref_non_dipende_dal_balance_ne_dall_ordine():
    a = {r.raw_ref for r in parse_statement_text(STATEMENT_1).rows_by_currency["CHF"]}
    b = [r.raw_ref for r in parse_statement_text(STATEMENT_2).rows_by_currency["CHF"]]
    # le 6 righe dal 09/10 al 16/10 coincidono, le 3 dopo sono nuove
    assert len(set(b) & a) == 6
    assert len(set(b) - a) == 3


def test_raw_ref_deterministico():
    x = [r.raw_ref for r in parse_statement_text(STATEMENT_1).rows_by_currency["CHF"]]
    y = [r.raw_ref for r in parse_statement_text(STATEMENT_1).rows_by_currency["CHF"]]
    assert x == y


def test_ordine_decrescente_riordinato():
    righe = STATEMENT_1[len(BOM + HEADER):].splitlines(keepends=True)
    testo = HEADER + "".join(reversed(righe))
    p = parse_statement_text(testo)
    assert p.reversed_order
    assert p.balances["CHF"].balance == Decimal("3202.2")
    ref_ok = [r.raw_ref for r in parse_statement_text(STATEMENT_1).rows_by_currency["CHF"]]
    assert sorted(r.raw_ref for r in p.rows_by_currency["CHF"]) == sorted(ref_ok)


def test_saldo_che_non_chiude_rifiuta_il_file():
    rotto = STATEMENT_1.replace(",9.5,0,2707.2", ",9.5,0,2707.1")
    with pytest.raises(StatementParseError, match="non chiude"):
        parse_statement_text(rotto)


@pytest.mark.parametrize("sostituto", ["1'450", "1,450", "-1450", "1450 CHF", ""])
def test_importo_in_formato_inatteso_rifiuta(sostituto):
    testo = STATEMENT_1.replace("Monthly rent,1450,0", f'Monthly rent,"{sostituto}",0')
    with pytest.raises(StatementParseError):
        parse_statement_text(testo)


def test_header_inatteso_rifiuta():
    with pytest.raises(StatementParseError, match="header"):
        parse_statement_text(STATEMENT_1.replace("Narrative", "Description"))


def test_data_non_iso_rifiuta():
    with pytest.raises(StatementParseError, match="ISO"):
        parse_statement_text(STATEMENT_1.replace("CHF,2026-10-07,2026-10-07,Out",
                                                 "CHF,07.10.2026,2026-10-07,Out"))


def test_debit_e_credit_insieme_rifiuta():
    with pytest.raises(StatementParseError, match="entrambi"):
        parse_statement_text(STATEMENT_1.replace("SAMPLETOWN YY,23.8,0,", "SAMPLETOWN YY,23.8,1,"))


def test_type_sconosciuto_contato_non_inventato():
    testo = STATEMENT_1.replace("Alpian Credit,,0,35", "Tipo Nuovo,,0,35")
    p = parse_statement_text(testo)
    assert p.unknown_types == {"Tipo Nuovo": 1}
    nuovo = [r for r in p.rows_by_currency["CHF"] if r.type == "Tipo Nuovo"][0]
    assert nuovo.category is None


def test_solo_intestazione_nessuna_riga():
    p = parse_statement_text(BOM + HEADER)
    assert p.n_rows == 0 and p.balances == {}


def test_saldo_negativo_accettato():
    testo = BOM + HEADER + (
        "CHF,2026-10-05,2026-10-05,Debit Card Purchase,X;Y,5,0,-5\n"
        "CHF,2026-10-06,2026-10-06,Incoming Local Payment,A-B,0,10,5\n")
    p = parse_statement_text(testo)
    assert p.balances["CHF"].balance == Decimal("5")


def test_controparte_bonifico_senza_trattino():
    assert counterparty_from("Incoming Local Payment", "SOLO NOME") == "SOLO NOME"
    assert counterparty_from("Alpian Credit", "qualcosa") is None
