"""Test del riempimento dei BUCHI Revolut dall'estratto conto per periodo.

Scenario sintetico, valori inventati:
- il conto EUR ha righe del consolidato fino al 19/05 e righe Enable Banking dal 23/06;
- sul primo giorno EB, EB ha perso due ricariche e registra il giroconto al pocket
  col segno invertito (+0,50 invece di −0,50);
- una riga iniziata il 19/05 e completata il 20/05 non c'è in nessuna delle due fonti;
- il pocket (prodotto «Savings») NON si importa;
- un conto senza righe EB non ha un confine sicuro: si salta.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from connectors.revolutcsv.account_statement import parse_account_statement_text
from connectors.revolutcsv.db import DIALECT_SQLITE
from connectors.revolutcsv.gapfill import run_gapfill

D = DIALECT_SQLITE

HEADER = "Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance\n"

ESTRATTO = HEADER + "\n".join([
    # fuori finestra (prima dell'ultima data del consolidato): mai scritta
    "Card Payment,Current,2026-05-03 10:00:00,2026-05-03 10:00:00,Vecchio,-1.50,0.00,EUR,COMPLETED,120.00",
    # bordo basso: già nel consolidato (stessa data di completamento e importo)
    "Card Payment,Current,2026-05-19 10:00:00,2026-05-19 10:00:00,Bar,-3.00,0.00,EUR,COMPLETED,117.00",
    # iniziata un giorno, completata il giorno dopo: manca ovunque -> nuova
    "Card Payment,Current,2026-05-19 22:00:00,2026-05-20 08:00:00,Cena,-21.00,0.00,EUR,COMPLETED,96.00",
    # due righe identiche dentro il buco -> entrambe nuove
    "Card Payment,Current,2026-05-26 09:00:00,2026-05-26 09:00:00,Caffe,-4.00,0.00,EUR,COMPLETED,92.00",
    "Card Payment,Current,2026-05-26 09:00:00,2026-05-26 09:00:00,Caffe,-4.00,0.00,EUR,COMPLETED,88.00",
    # bordo alto (primo giorno EB): ricarica persa da EB -> nuova
    "Topup,Current,2026-06-23 22:00:00,2026-06-23 22:00:00,Top-up by *0000,640.00,0.00,EUR,COMPLETED,728.00",
    # bordo alto: ricarica già in EB -> presente
    "Topup,Current,2026-06-23 22:01:00,2026-06-23 22:01:00,Top-up by *0000,310.00,0.00,EUR,COMPLETED,1038.00",
    # bordo alto: giroconto al pocket, EB lo ha col segno opposto -> presente
    "Transfer,Current,2026-06-23 22:02:00,2026-06-23 22:02:00,To pocket EUR X from EUR,-0.50,0.00,EUR,COMPLETED,1037.50",
    # dopo l'inizio di EB: competenza EB, mai scritta
    "Card Payment,Current,2026-06-30 10:00:00,2026-06-30 10:00:00,Dopo,-11.00,0.00,EUR,COMPLETED,1026.50",
    # pocket: non importato
    "Transfer,Savings,2026-05-26 10:00:00,2026-05-26 10:00:00,To pocket EUR X from EUR,1.30,0.00,EUR,COMPLETED,11.30",
    # USD dentro il buco -> nuova, base EUR a NULL (la valorizza il backfill BCE)
    "Card Payment,Current,2026-05-03 10:00:00,2026-05-03 10:00:00,Shop,-5.50,0.00,USD,COMPLETED,12.00",
    # CHF: il conto non ha righe EB -> nessun confine sicuro, saltata
    "Card Payment,Current,2026-05-03 10:00:00,2026-05-03 10:00:00,Shop,-5.50,0.00,CHF,COMPLETED,12.00",
    # REVERTED: mai scritta
    "Card Payment,Current,2026-05-27 10:00:00,,Annullato,-8.20,0.00,EUR,REVERTED,",
]) + "\n"


@pytest.fixture()
def db(conn):
    """Estende lo scenario del conftest con righe del consolidato e di EB sui bordi."""
    conn.execute("DELETE FROM transactions")
    righe = [
        # conto 1 (EUR, più righe EB): consolidato fino al 19/05, EB dal 23/06
        (1, "2026-05-12", "-6.40", "EUR", None, "revcsv:a1"),
        (1, "2026-05-19", "-3.00", "EUR", None, "revcsv:a2"),
        (1, "2026-06-23", "0.50", "EUR", "To EUR MB:uuid", "eb:e1"),   # segno invertito da EB
        (1, "2026-06-23", "310.00", "EUR", "Top-Up by *0000", "eb:e2"),
        (1, "2026-06-30", "-11.00", "EUR", "Dopo", "eb:e3"),
        # conto 2 (EUR, pocket per EB): una riga EB sola
        (2, "2026-05-20", "0.25", "EUR", "To EUR MB:uuid", "eb:p1"),
        # conto 3 (USD): consolidato fino al 14/04, EB dal 09/06
        (3, "2026-04-14", "-1.80", "USD", None, "revcsv:u1"),
        (3, "2026-06-09", "-3.30", "USD", None, "eb:u2"),
        # conto 4 (CHF): solo consolidato, nessuna riga EB
        (4, "2026-02-24", "-2.20", "CHF", None, "revcsv:c1"),
    ]
    conn.executemany(
        "INSERT INTO transactions (account_id, date, amount, currency, description, raw_ref, base_currency) "
        "VALUES (?, ?, ?, ?, ?, ?, 'EUR')", righe)
    conn.commit()
    return conn


@pytest.fixture()
def parsed():
    return parse_account_statement_text(ESTRATTO)


def _righe(conn, account_id, prefisso="revstm:%"):
    return conn.execute(
        "SELECT date, amount, amount_base, category FROM transactions "
        "WHERE account_id = ? AND raw_ref LIKE ? ORDER BY date, amount",
        (account_id, prefisso)).fetchall()


def test_finestra_tra_ultimo_csv_e_primo_eb(db, parsed):
    rep = run_gapfill(db, D, parsed, dry_run=True).by_key[("Current", "EUR")]
    assert rep.account_id == 1
    assert (rep.window_lo, rep.window_hi) == (date(2026, 5, 19), date(2026, 6, 23))


def test_scrive_solo_le_righe_mancanti_dentro_la_finestra(db, parsed):
    rep = run_gapfill(db, D, parsed).by_key[("Current", "EUR")]
    assert rep.new == 4                 # 20/05, 2x 26/05, ricarica 640 del 23/06
    assert rep.already_present == 3     # bordo basso, ricarica 310, pocket col segno opposto
    assert rep.sign_mismatch == 1
    assert rep.outside_window == 2      # 03/05 e 30/06
    scritte = _righe(db, 1)
    assert [(r[0], Decimal(str(r[1]))) for r in scritte] == [
        ("2026-05-20", Decimal("-21")),
        ("2026-05-26", Decimal("-4")),
        ("2026-05-26", Decimal("-4")),
        ("2026-06-23", Decimal("640")),
    ]
    assert scritte[-1][3] == "TOPUP"


def test_nessuna_riga_fuori_finestra_o_di_competenza_eb(db, parsed):
    run_gapfill(db, D, parsed)
    date_scritte = {r[0] for r in _righe(db, 1)}
    assert "2026-05-03" not in date_scritte
    assert "2026-06-30" not in date_scritte


def test_pocket_savings_non_importato(db, parsed):
    report = run_gapfill(db, D, parsed)
    assert report.by_key[("Savings", "EUR")].skip_reason == "savings-non-importato"
    assert _righe(db, 2) == []


def test_conto_senza_righe_eb_saltato(db, parsed):
    rep = run_gapfill(db, D, parsed).by_key[("Current", "CHF")]
    assert rep.skip_reason == "no-eb"
    assert _righe(db, 4) == []


def test_valuta_estera_scritta_con_base_null(db, parsed):
    rep = run_gapfill(db, D, parsed).by_key[("Current", "USD")]
    assert (rep.window_lo, rep.window_hi, rep.new) == (date(2026, 4, 14), date(2026, 6, 9), 1)
    [(d, amount, base, cat)] = _righe(db, 3)
    assert (d, base, cat) == ("2026-05-03", None, "CARD_PAYMENT")


def test_idempotente_secondo_run_zero_nuove(db, parsed):
    run_gapfill(db, D, parsed)
    prima = db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    rep = run_gapfill(db, D, parsed).by_key[("Current", "EUR")]
    assert rep.new == 0
    assert rep.already_imported == 4
    # la finestra NON si sposta dopo l'import (le righe revstm non la ridefiniscono)
    assert (rep.window_lo, rep.window_hi) == (date(2026, 5, 19), date(2026, 6, 23))
    assert db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == prima


def test_dry_run_non_scrive(db, parsed):
    prima = db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    rep = run_gapfill(db, D, parsed, dry_run=True).by_key[("Current", "EUR")]
    assert rep.new == 4                 # conteggio simulato
    assert db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == prima


def test_riga_identica_gia_presente_una_volta_ne_aggiunge_una_sola(db):
    # sul giorno di bordo il consolidato ha UNA riga da −3,00; l'estratto ne ha DUE
    # identiche (due caffè): se ne aggiunge esattamente una (abbinamento a multiinsieme)
    riga = "Card Payment,Current,2026-05-19 10:00:00,2026-05-19 10:00:00,Bar,-3.00,0.00,EUR,COMPLETED,117.00"
    parsed = parse_account_statement_text(HEADER + riga + "\n" + riga + "\n")
    rep = run_gapfill(db, D, parsed).by_key[("Current", "EUR")]
    assert (rep.already_present, rep.new) == (1, 1)
    assert len(_righe(db, 1)) == 1


def test_non_completate_mai_scritte(db, parsed):
    run_gapfill(db, D, parsed)
    assert db.execute("SELECT COUNT(*) FROM transactions WHERE date = '2026-05-27'").fetchone()[0] == 0
