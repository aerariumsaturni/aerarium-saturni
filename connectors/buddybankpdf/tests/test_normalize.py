"""Test di parsing/segmentazione/checksum/normalizzazione (dati SINTETICI, offline).

Coprono: importi/date
italiani, filtro boilerplate, record a cavallo pagina, importo sulla baseline di
apertura E riga col solo importo, checksum al centesimo FAIL LOUD, riuso del parser
italiano EB per categoria/esercente, raw_ref idempotente col CODICE-RIF.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from connectors.buddybankpdf.extract import Line
from connectors.buddybankpdf.normalize import (
    RAW_REF_PREFIX,
    ChecksumError,
    StatementParseError,
    is_boilerplate,
    normalize_records,
    parse_amount_it,
    parse_date_it,
    parse_lines,
    verify_checksum,
)


def L(text: str, amount: str | None = None) -> Line:
    return Line(text=text, amount=amount)


# --- parse_amount_it / parse_date_it (formato italiano) -----------------------------

@pytest.mark.parametrize("text,expected", [
    ("-31,95", Decimal("-31.95")),
    ("65,00", Decimal("65.00")),
    ("1.250,00", Decimal("1250.00")),
    ("3.417,25", Decimal("3417.25")),
    ("-2.345.678,90", Decimal("-2345678.90")),
    ("0,00", Decimal("0.00")),
])
def test_parse_amount_it(text, expected):
    assert parse_amount_it(text) == expected


@pytest.mark.parametrize("bad", ["", "  ", "abc", "31.95", "1,300.00", None])
def test_parse_amount_it_invalid_raises(bad):
    with pytest.raises(ValueError):
        parse_amount_it(bad)


@pytest.mark.parametrize("text,expected", [
    ("14.03.2019", date(2019, 3, 14)),
    ("22.08.2026", date(2026, 8, 22)),
])
def test_parse_date_it(text, expected):
    assert parse_date_it(text) == expected


@pytest.mark.parametrize("bad", ["", "2019-03-14", "32.13.2019", "14.03.19", None])
def test_parse_date_it_invalid_raises(bad):
    with pytest.raises(ValueError):
        parse_date_it(bad)


# --- is_boilerplate: SOLO pattern non personali (il blocco indirizzo NON è qui) -----

@pytest.mark.parametrize("text", [
    "Data contabile Data valuta Importo",
    "Data contabile  Data valuta      Importo",   # seconda variante di spaziatura
    "Pagina 1 di 42",
    "Pagina 42 di 42",
    "LISTA MOVIMENTI",
    "Filiale 12345 Numero conto 0000000000000 Divisa EUR",
    "Data da 03.02.2019 Data a 22.08.2026 Saldo Al 22.08.2026 8.888,88",
    "22 agosto 2026 08.15.07",                    # timestamp dell'export
    '"Il presente documento non costituisce in alcun modo rendicontazione '
    'ufficiale dei movimenti di conto corrente"',
])
def test_boilerplate_matches(text):
    assert is_boilerplate(text)


@pytest.mark.parametrize("text", [
    "03.02.2019 03.02.2019 7100-40021-3312-05",   # apertura record
    "03.02.2019 Saldo iniziale",                   # righe saldo: NON boilerplate
    "22.08.2026 Saldo finale",
    "ACCREDITI VARI",
    "PAGAMENTO Contactless del 19/06/2019",
    "CARTA *0001 DI EUR 31,95",
    "DATAEXAMPLE PAGAMENTI SRL",                      # descrizione che inizia per 'Data'... quasi
])
def test_non_boilerplate_kept(text):
    assert not is_boilerplate(text)


# --- parse_lines: segmentazione dei record ------------------------------------------

def test_parse_lines_finds_all_records(statement_lines):
    parsed = parse_lines(statement_lines)
    assert len(parsed.records) == 4
    assert [r.amount for r in parsed.records] == [
        Decimal("65.00"), Decimal("-31.95"), Decimal("1250.00"), Decimal("-48.70")]


def test_parse_lines_record_fields(statement_lines):
    r1 = parse_lines(statement_lines).records[0]
    assert r1.date == date(2019, 2, 3)          # data CONTABILE (la prima)
    assert r1.value_date == date(2019, 2, 3)
    assert r1.ref == "7100-40021-3312-05"
    assert r1.description == "ACCREDITI VARI BR Prot. 1000012345 SAMPLE WELCOME BONUS"


def test_record_across_page_break_is_not_interrupted(statement_lines):
    # R2: footer + disclaimer + header colonne in MEZZO alle righe di descrizione
    r2 = parse_lines(statement_lines).records[1]
    assert r2.description == ("PAGAMENTO Contactless del 19/06/2019 "
                              "CARTA *0001 DI EUR 31,95 EXAMPLE GROCER")
    assert r2.amount == Decimal("-31.95")
    assert r2.date == date(2019, 6, 21)          # contabile, non la valuta 19.06


def test_record_closed_by_standalone_amount_line(statement_lines):
    r3 = parse_lines(statement_lines).records[2]
    assert r3.amount == Decimal("1250.00")
    assert r3.ref == "7100-40023-8841-02"
    assert r3.description == "BONIFICO A VOSTRO FAVORE BONIFICO SEPA DA JANE EXAMPLE"


def test_saldo_rows_captured(statement_lines):
    parsed = parse_lines(statement_lines)
    assert parsed.saldo_iniziale == (date(2019, 2, 3), Decimal("120.00"))
    assert parsed.saldo_finale == (date(2026, 8, 22), Decimal("1354.35"))


def test_preamble_lines_outside_records_are_counted_not_kept(statement_lines):
    # blocco indirizzo (3 righe sintetiche, come nel PDF: nome + 2 righe):
    # fuori da ogni record -> scartato e CONTATO, mai nelle descrizioni
    parsed = parse_lines(statement_lines)
    assert parsed.skipped_outside_records == 3
    all_desc = " ".join(r.description for r in parsed.records)
    assert "EXAMPLE JANE" not in all_desc and "VIA DEGLI ESEMPI" not in all_desc


def test_record_with_two_amounts_fails_loud():
    lines = [
        L("03.02.2019 Saldo iniziale", "0,00"),
        L("03.02.2019 03.02.2019 9217-1", "40,00"),
        L("DESCRIZIONE"),
        L("", "1,00"),                             # secondo importo nello stesso record
        L("22.08.2026 Saldo finale", "41,00"),
    ]
    with pytest.raises(StatementParseError):
        parse_lines(lines)


def test_record_without_amount_fails_loud():
    lines = [
        L("03.02.2019 Saldo iniziale", "0,00"),
        L("03.02.2019 03.02.2019 9217-1"),
        L("DESCRIZIONE SENZA IMPORTO"),
        L("22.08.2026 Saldo finale", "0,00"),
    ]
    with pytest.raises(StatementParseError):
        parse_lines(lines)


def test_amount_line_outside_any_record_fails_loud():
    lines = [
        L("03.02.2019 Saldo iniziale", "0,00"),
        L("", "99,99"),                            # importo orfano, nessun record aperto
        L("22.08.2026 Saldo finale", "0,00"),
    ]
    with pytest.raises(StatementParseError):
        parse_lines(lines)


def test_duplicate_saldo_iniziale_fails_loud():
    lines = [
        L("03.02.2019 Saldo iniziale", "0,00"),
        L("04.02.2019 Saldo iniziale", "1,00"),
    ]
    with pytest.raises(StatementParseError):
        parse_lines(lines)


# --- verify_checksum: se i conti non tornano ci si ferma ----------------------------------

def test_checksum_ok(statement_lines):
    verify_checksum(parse_lines(statement_lines))  # non deve sollevare


def test_checksum_mismatch_fails_loud(statement_lines):
    lines = list(statement_lines)
    lines[-3] = L("22.08.2026 Saldo finale", "1.354,36")  # un centesimo in più
    with pytest.raises(ChecksumError):
        verify_checksum(parse_lines(lines))


def test_checksum_requires_both_saldo_rows(statement_lines):
    lines = [l for l in statement_lines if "Saldo iniziale" not in l.text]
    with pytest.raises(ChecksumError):
        verify_checksum(parse_lines(lines))


# --- normalize_records: schema comune + parser italiano EB riusato -------------------

@pytest.fixture()
def rows(statement_lines):
    return normalize_records(parse_lines(statement_lines).records)


def test_normalize_reuses_italian_parser_for_card_payment(rows):
    r2 = rows[1]
    assert r2.category == "CARD_PAYMENT"
    assert r2.counterparty == "EXAMPLE GROCER"     # esercente dopo 'DI EUR 31,95'


def test_normalize_reuses_italian_parser_for_transfer(rows):
    r3 = rows[2]
    assert r3.category == "TRANSFER"
    assert r3.counterparty == "JANE EXAMPLE"        # ordinante dopo 'DA'


def test_normalize_unknown_pattern_stays_null(rows):
    r1 = rows[0]                                    # 'ACCREDITI VARI...': nessun pattern
    assert r1.category is None and r1.counterparty is None


def test_normalize_eur_convention(rows):
    for r in rows:
        assert r.currency == "EUR"
        assert r.amount_base == r.amount            # importi base in EUR
        assert r.fx_rate == Decimal("1.0")


def test_normalize_dates_and_amounts(rows):
    assert [(r.date, r.amount) for r in rows] == [
        (date(2019, 2, 3), Decimal("65.00")),
        (date(2019, 6, 21), Decimal("-31.95")),
        (date(2019, 11, 14), Decimal("1250.00")),
        (date(2026, 8, 22), Decimal("-48.70")),
    ]


# --- raw_ref: idempotente, col CODICE-RIF dentro -------------------------------------

def test_raw_ref_prefix_and_determinism(statement_lines, rows):
    rows2 = normalize_records(parse_lines(statement_lines).records)
    assert all(r.raw_ref.startswith(RAW_REF_PREFIX) for r in rows)
    assert [r.raw_ref for r in rows] == [r.raw_ref for r in rows2]  # deterministico
    assert len({r.raw_ref for r in rows}) == len(rows)              # tutti distinti


def test_raw_ref_distinguishes_same_date_amount_by_ref():
    recs = parse_lines([
        L("03.02.2019 Saldo iniziale", "0,00"),
        L("03.02.2019 03.02.2019 REF-A", "-5,00"),
        L("DESC A"),
        L("03.02.2019 03.02.2019 REF-B", "-5,00"),  # stessa data+importo, ref diverso
        L("DESC B"),
        L("22.08.2026 Saldo finale", "-10,00"),
    ]).records
    r = normalize_records(recs)
    assert r[0].raw_ref != r[1].raw_ref


def test_raw_ref_distinguishes_identical_triples_by_occurrence():
    # difesa: PERFINO con (ref, data, importo) identici i raw_ref restano distinti
    recs = parse_lines([
        L("03.02.2019 Saldo iniziale", "0,00"),
        L("03.02.2019 03.02.2019 REF-X", "-5,00"),
        L("DESC 1"),
        L("03.02.2019 03.02.2019 REF-X", "-5,00"),
        L("DESC 2"),
        L("22.08.2026 Saldo finale", "-10,00"),
    ]).records
    r = normalize_records(recs)
    assert r[0].raw_ref != r[1].raw_ref
