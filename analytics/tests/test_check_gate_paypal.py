"""cancello di riconciliazione del saldo PayPal, per valuta.

Registro SINTETICO su SQLite (schema dei test EB, che include la migrazione 012). Si verifica:
saldo coerente -> PASS con apertura stampata; riga `carta` promossa per errore -> FAIL con
scarto = importo; `in_attesa` ambigua oltre la finestra -> FAIL; apertura calcolata una volta;
per valuta, nessuna conversione; righe in attesa alla data d'apertura che diventano `carta` in
seguito non falsano lo scarto.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from analytics import check_gate_paypal as gate

SCHEMA = (Path(__file__).resolve().parents[2] / "connectors" / "enablebanking" / "tests"
          / "schema_sqlite.sql")
sqlite3.register_adapter(Decimal, str)

D0 = date(2026, 10, 26)
OGGI = date(2026, 11, 20)


class Registro:
    def __init__(self):
        self.c = sqlite3.connect(":memory:")
        self.c.executescript(SCHEMA.read_text(encoding="utf-8"))
        self.acc = {}
        for v in ("EUR", "USD"):
            self.c.execute("INSERT INTO accounts (source, name, type, currency, institution) "
                           "VALUES ('enablebanking', ?, 'bank', ?, 'PayPal')", (f"h:{v}", v))
            self.acc[v] = self.c.execute("SELECT last_insert_rowid()").fetchone()[0]
        self.c.execute("INSERT INTO accounts (source, name, type, currency, institution) "
                       "VALUES ('enablebanking', 'rev', 'bank', 'EUR', 'Revolut')")
        self.n = 0

    def saldo(self, valuta, giorno, importo):
        self.c.execute("INSERT INTO balances (account_id, balance, currency, balance_base, "
                       "as_of_date, base_currency) VALUES (?, ?, ?, ?, ?, 'EUR') "
                       "ON CONFLICT (account_id, currency, as_of_date) DO UPDATE SET "
                       "balance = excluded.balance",
                       (self.acc[valuta], importo, valuta, importo, giorno.isoformat()))

    def mov(self, valuta, giorno, importo, stato, segnalazione=None):
        self.n += 1
        self.c.execute("INSERT INTO paypal_movimenti (raw_ref, account_id, date, amount, currency, "
                       "stato, segnalazione) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (f"eb:m{self.n}", self.acc[valuta], giorno.isoformat(), importo, valuta,
                        stato, segnalazione))
        return f"eb:m{self.n}"

    def esegui(self, oggi=OGGI):
        return gate.evaluate(self.c, gate.DIALECT_SQLITE, oggi=oggi)


@pytest.fixture()
def reg():
    r = Registro()
    yield r
    r.c.close()


def _per_valuta(esiti):
    return {e["valuta"]: e for e in esiti}


def test_saldo_coerente_pass_con_apertura(reg):
    reg.mov("EUR", date(2026, 9, 1), 50.0, "saldo")          # storico prima di d0
    reg.mov("EUR", date(2026, 10, 20), -5.0, "carta")         # non tocca il saldo
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 2), 30.0, "saldo")
    reg.mov("EUR", date(2026, 11, 5), -12.5, "saldo")
    reg.mov("EUR", date(2026, 11, 8), -40.0, "carta")
    reg.saldo("EUR", OGGI, 117.5)
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["ok"] is True
    assert e["apertura"] == pytest.approx(50.0)               # 100 - 50 (movimenti <= d0)
    assert e["scarto"] == pytest.approx(0.0)
    assert e["per_stato"] == {"carta": 2, "saldo": 3, "in_attesa": 0}
    testo = gate.format_report(e)
    assert "apertura" in testo.lower() and "PASS" in testo


def test_riga_carta_promossa_per_errore_fail_scarto_uguale_importo(reg):
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 2), -23.0, "saldo")         # in realta' pagata con carta
    reg.saldo("EUR", OGGI, 100.0)
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["ok"] is False
    assert e["scarto"] == pytest.approx(23.0)
    assert "FAIL" in gate.format_report(e)


def test_soglia_max_fra_una_unita_e_lo_0_5_percento(reg):
    reg.saldo("EUR", D0, 1000.0)
    reg.mov("EUR", date(2026, 11, 2), -4.0, "saldo")          # scarto 4 < 0,5% di 1000 = 5
    reg.saldo("EUR", OGGI, 1000.0)
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["soglia"] == pytest.approx(5.0) and e["ok"] is True
    reg2 = Registro()
    reg2.saldo("EUR", D0, 10.0)
    reg2.mov("EUR", date(2026, 11, 2), -0.9, "saldo")         # scarto 0,9 < 1 unita'
    reg2.saldo("EUR", OGGI, 10.0)
    e2 = _per_valuta(reg2.esegui())["EUR"]
    assert e2["soglia"] == pytest.approx(1.0) and e2["ok"] is True


def test_acquisto_con_carta_in_attesa_pass(reg):
    # in attesa ma pagato con carta: NON tocca il saldo -> l'ipotesi «nessuna dal saldo» spiega
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 16), -40.0, "in_attesa")
    reg.saldo("EUR", OGGI, 100.0)
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["ok"] is True and e["n_ipotizzate_saldo"] == 0 and e["n_in_attesa_considerate"] == 1
    assert e["scarto"] == pytest.approx(0.0)


def test_spesa_dal_saldo_in_attesa_pass(reg):
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 18), -10.0, "in_attesa")    # tocca il saldo, non ancora decisa
    reg.saldo("EUR", OGGI, 90.0)
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["ok"] is True and e["n_ipotizzate_saldo"] == 1
    assert e["scarto_solo_saldo"] == pytest.approx(-10.0) and e["scarto"] == pytest.approx(0.0)


def test_combinazione_carta_e_saldo_in_attesa_pass(reg):
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 2), 30.0, "saldo")
    reg.mov("EUR", date(2026, 11, 15), -40.0, "in_attesa")    # carta
    reg.mov("EUR", date(2026, 11, 16), -12.5, "in_attesa")    # dal saldo
    reg.mov("EUR", date(2026, 11, 17), 7.0, "in_attesa")      # entrata sul saldo
    reg.mov("EUR", date(2026, 11, 18), -3.0, "in_attesa")     # carta
    reg.saldo("EUR", OGGI, 124.5)                              # 100 + 30 - 12,5 + 7
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["ok"] is True and e["n_ipotizzate_saldo"] == 2 and e["n_in_attesa_considerate"] == 4
    assert "ipotizzate" in gate.format_report(e)


def test_scarto_non_spiegabile_dalle_righe_in_attesa_fail(reg):
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 16), -40.0, "in_attesa")
    reg.mov("EUR", date(2026, 11, 17), -3.0, "in_attesa")
    reg.saldo("EUR", OGGI, 75.0)                               # -25: nessun sottoinsieme
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["ok"] is False and "FAIL" in gate.format_report(e)


def test_limite_noto_errore_vero_mascherato_dalle_righe_in_attesa(reg):
    # LIMITE DICHIARATO: una riga carta promossa per
    # errore come «saldo» può essere compensata da un sottoinsieme di righe in attesa -> PASS temporaneo.
    # Quando le righe in attesa si decidono (~10 gg) lo scarto ricompare e il cancello torna FAIL.
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 2), -23.0, "saldo")         # errore: in realta' pagata con carta
    reg.mov("EUR", date(2026, 11, 16), 23.0, "in_attesa")     # entrata non ancora decisa
    reg.saldo("EUR", OGGI, 100.0)
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["ok"] is True and e["n_ipotizzate_saldo"] == 1   # mascherato finche' resta in attesa
    reg.c.execute("UPDATE paypal_movimenti SET stato = 'carta' WHERE amount = 23.0")
    e2 = _per_valuta(reg.esegui())["EUR"]
    assert e2["ok"] is False and e2["scarto"] == pytest.approx(23.0)   # deciso -> l'errore riemerge


def test_righe_in_attesa_dopo_il_giorno_del_saldo_non_si_ipotizzano(reg):
    reg.saldo("EUR", D0, 100.0)
    reg.saldo("EUR", date(2026, 11, 10), 90.0)
    reg.mov("EUR", date(2026, 11, 12), -10.0, "in_attesa")    # dopo l'ultimo saldo
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["ok"] is False and e["n_in_attesa_considerate"] == 0


def test_troppe_righe_in_attesa_fail_esplicito(reg):
    reg.saldo("EUR", D0, 100.0)
    for i in range(gate.MAX_IN_ATTESA + 1):
        reg.mov("EUR", date(2026, 11, 1 + i % 18), -1.0, "in_attesa")
    reg.saldo("EUR", OGGI, 100.0)
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["ok"] is False and "troppe righe in attesa" in gate.format_report(e)


def test_ambigua_oltre_la_finestra_fail(reg):
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 1), -10.0, "in_attesa", segnalazione="ambigua")
    reg.saldo("EUR", OGGI, 90.0)
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["scarto"] == pytest.approx(0.0)
    assert e["ok"] is False and e["ambigue_scadute"] == 1


def test_ambigua_dentro_la_finestra_non_fallisce(reg):
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 15), -10.0, "in_attesa", segnalazione="ambigua")
    reg.saldo("EUR", OGGI, 90.0)
    assert _per_valuta(reg.esegui())["EUR"]["ok"] is True


def test_apertura_calcolata_una_volta(reg):
    reg.mov("EUR", date(2026, 9, 1), 50.0, "saldo")
    reg.saldo("EUR", D0, 100.0)
    reg.esegui()
    riga1 = reg.c.execute("SELECT valuta, d0, saldo_d0, importo, calcolata_il "
                          "FROM paypal_apertura").fetchall()
    # il saldo di d0 viene riscritto (stesso giorno) e arriva un'altra riga storica:
    reg.saldo("EUR", D0, 999.0)
    reg.mov("EUR", date(2026, 9, 2), 7.0, "saldo")
    reg.esegui()
    assert reg.c.execute("SELECT valuta, d0, saldo_d0, importo, calcolata_il "
                         "FROM paypal_apertura").fetchall() == riga1


def test_righe_in_attesa_a_d0_decise_dopo_non_falsano_lo_scarto(reg):
    # due righe in attesa il giorno d'apertura: una poi risulta pagata con carta, l'altra dal saldo
    m1 = reg.mov("EUR", date(2026, 10, 25), -20.0, "in_attesa")
    m2 = reg.mov("EUR", date(2026, 10, 26), 5.0, "in_attesa")
    reg.saldo("EUR", D0, 100.0)
    reg.esegui(oggi=D0)
    reg.c.execute("UPDATE paypal_movimenti SET stato = 'carta' WHERE raw_ref = ?", (m1,))
    reg.c.execute("UPDATE paypal_movimenti SET stato = 'saldo' WHERE raw_ref = ?", (m2,))
    reg.saldo("EUR", OGGI, 100.0)
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["scarto"] == pytest.approx(0.0) and e["ok"] is True
    assert e["apertura_registrata"] == pytest.approx(100.0)   # stampata, non usata alla cieca
    assert e["apertura"] == pytest.approx(95.0)               # segue gli stati correnti


def test_per_valuta_senza_conversione(reg):
    reg.saldo("EUR", D0, 100.0)
    reg.saldo("USD", D0, 10.0)
    reg.mov("USD", date(2026, 11, 3), -4.0, "saldo")
    reg.saldo("EUR", OGGI, 100.0)
    reg.saldo("USD", OGGI, 6.0)
    esiti = _per_valuta(reg.esegui())
    assert set(esiti) == {"EUR", "USD"}
    assert esiti["USD"]["saldo"] == pytest.approx(6.0) and esiti["USD"]["scarto"] == pytest.approx(0)


def test_gemelle_tardive_stampate(reg):
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 2), -5.0, "saldo", segnalazione="gemella_tardiva")
    reg.saldo("EUR", OGGI, 95.0)
    e = _per_valuta(reg.esegui())["EUR"]
    assert len(e["gemelle_tardive"]) == 1
    assert "tardiv" in gate.format_report(e).lower()


def test_main_exit_code(reg, monkeypatch, capsys):
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 2), -23.0, "saldo")
    reg.saldo("EUR", OGGI, 100.0)
    monkeypatch.setattr(gate, "_connect_postgres", lambda: reg.c)
    monkeypatch.setattr(gate, "DIALECT_MAIN", gate.DIALECT_SQLITE)
    assert gate.main(["--oggi", OGGI.isoformat()]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_nessun_conto_paypal_exit_0(monkeypatch, capsys):
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA.read_text(encoding="utf-8"))
    monkeypatch.setattr(gate, "_connect_postgres", lambda: c)
    monkeypatch.setattr(gate, "DIALECT_MAIN", gate.DIALECT_SQLITE)
    assert gate.main([]) == 0
    assert "nessun conto PayPal" in capsys.readouterr().out


def test_maturazione_del_cancello_da_env(reg, monkeypatch):
    reg.saldo("EUR", D0, 100.0)
    reg.mov("EUR", date(2026, 11, 8), -10.0, "in_attesa", segnalazione="ambigua")  # 12 gg prima
    reg.saldo("EUR", OGGI, 90.0)
    assert _per_valuta(reg.esegui())["EUR"]["ok"] is False
    monkeypatch.setenv("PAYPAL_MATURAZIONE_GIORNI", "14")
    assert _per_valuta(reg.esegui())["EUR"]["ok"] is True


def test_pagamento_misto_conta_solo_la_parte_dal_saldo(reg):
    reg.saldo("EUR", D0, 4.5)
    ref = reg.mov("EUR", date(2026, 11, 2), -35.0, "saldo")
    reg.saldo("EUR", OGGI, 0.0)
    assert _per_valuta(reg.esegui())["EUR"]["ok"] is False
    reg.c.execute("INSERT INTO transactions (account_id, date, amount, currency, raw_ref, "
                  "base_currency) VALUES (3, '2026-11-04', -30.5, 'EUR', 'eb:carta', 'EUR')")
    reg.c.execute("UPDATE paypal_movimenti SET gemella_tx_id = last_insert_rowid() "
                  "WHERE raw_ref = ?", (ref,))
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["ok"] is True and e["scarto"] == pytest.approx(0.0)


def test_misto_in_attesa_della_riga_bancaria_pass(reg):
    reg.saldo("EUR", D0, 30.0)
    reg.saldo("EUR", date(2026, 11, 17), 30.0)
    reg.mov("EUR", date(2026, 11, 18), -100.0, "in_attesa")   # 30 dal saldo, 70 dalla carta
    reg.saldo("EUR", OGGI, 0.0)
    e = _per_valuta(reg.esegui())["EUR"]
    assert e["ok"] is True and e["n_ipotizzate_saldo"] == 1


CAMBIO = date(2026, 11, 10)


def _registro_cambio(reg, eur: float, usd: list[tuple[date, float]], giorno=CAMBIO):
    """USD diventano `eur`; Enable Banking dà solo la riga in EUR. 1 EUR = 1,20 USD.
    `usd` = i saldi in USD dopo il primo (D0, 1000)."""
    reg.c.execute("INSERT INTO fx_rates (currency, date, rate_to_eur) VALUES ('USD', ?, 1.2)",
                  (D0.isoformat(),))
    reg.saldo("EUR", D0, 0.0)
    reg.saldo("EUR", OGGI, eur)
    for g, s in [(D0, 1000.0), *usd]:
        reg.saldo("USD", g, s)
    return _mov_cambio(reg, "EUR", giorno, eur)


def _mov_cambio(reg, valuta, giorno, importo):
    ref = reg.mov(valuta, giorno, importo, "saldo")
    reg.c.execute("UPDATE paypal_movimenti SET bank_transaction_code = "
                  "'PAYMENT/CURRENCY_TRANSFER' WHERE raw_ref = ?", (ref,))
    return ref


def _g(n):
    return date(2026, 11, n)


def _usd(reg):
    return _per_valuta(reg.esegui())["USD"]


def test_cambio_senza_la_gamba_in_uscita(reg):
    _registro_cambio(reg, 400.0, [(_g(9), 1000.0), (_g(11), 500.0)])     # 480 + 4% di costo
    e = _usd(reg)
    assert e["ok"] is True and [g[:2] for g in e["gambe_mancanti"]] == [(CAMBIO, -500.0)]
    assert "cambio del 2026-11-10: -500.00 USD" in gate.format_report(e)
    assert _per_valuta(reg.esegui())["EUR"]["gambe_mancanti"] == []


@pytest.mark.parametrize("dopo", [540.0, 440.0, 1000.0, 1500.0])
def test_un_salto_che_non_vale_il_cambio_non_si_spiega(reg, dopo):
    # -460 varrebbe meno di quanto è entrato (un cambio non rende), -560 troppo di più
    _registro_cambio(reg, 400.0, [(_g(9), 1000.0), (_g(11), dopo)])
    assert _usd(reg)["gambe_mancanti"] == []


def test_un_errore_dopo_il_cambio_si_vede(reg):
    _registro_cambio(reg, 400.0, [(_g(9), 1000.0), (_g(11), 500.0), (OGGI, 480.0)])
    e = _usd(reg)
    assert e["ok"] is False and e["scarto"] == pytest.approx(-20.0)


@pytest.mark.parametrize("giorno, stato", [(9, "saldo"), (10, "saldo"), (10, "in_attesa")])
def test_cambio_con_un_acquisto_vicino(reg, giorno, stato):
    _registro_cambio(reg, 400.0, [(_g(9), 1000.0), (_g(11), 440.0)])
    reg.mov("USD", _g(giorno), -60.0, stato)
    e = _usd(reg)
    assert e["ok"] is True and e["gambe_mancanti"][0][1] == -500.0


@pytest.mark.parametrize("giorno", [9, 10, 11])
def test_un_acquisto_piccolo_non_si_confonde_col_costo_del_cambio(reg, giorno):
    # 400 EUR = 480 USD; il cambio costa 490 (2%) e in quei giorni si spendono altri 10
    _registro_cambio(reg, 400.0, [(_g(9), 1000.0), (_g(11), 500.0), (OGGI, 500.0)])
    reg.mov("USD", _g(giorno), -10.0, "saldo")
    e = _usd(reg)
    assert e["scarto"] == pytest.approx(0.0)
    assert e["gambe_mancanti"][0][1] == -490.0


def test_una_gamba_vera_va_al_cambio_del_suo_valore(reg):
    _registro_cambio(reg, 400.0, [(_g(9), 1000.0), (_g(11), 400.0)])      # -500 senza riga
    _mov_cambio(reg, "EUR", CAMBIO, 80.0)
    _mov_cambio(reg, "USD", CAMBIO, -100.0)
    e = _usd(reg)
    assert e["ok"] is True and [g[1] for g in e["gambe_mancanti"]] == [-500.0]


def test_un_cambio_vicino_fra_altre_valute_non_disturba(reg):
    _registro_cambio(reg, 400.0, [(_g(9), 1000.0), (_g(11), 500.0), (_g(12), 500.0)])
    reg.c.execute("INSERT INTO accounts (source, name, type, currency, institution) "
                  "VALUES ('enablebanking', 'h:GBP', 'bank', 'GBP', 'PayPal')")
    reg.acc["GBP"] = reg.c.execute("SELECT last_insert_rowid()").fetchone()[0]
    reg.c.execute("INSERT INTO fx_rates (currency, date, rate_to_eur) VALUES ('GBP', ?, 0.8)",
                  (D0.isoformat(),))
    _mov_cambio(reg, "GBP", _g(11), 200.0)
    e = _usd(reg)
    assert e["ok"] is True and [g[1] for g in e["gambe_mancanti"]] == [-500.0]


@pytest.mark.parametrize("secondo", [10, 11])
def test_cambi_vicini_si_giudicano_insieme(reg, secondo):
    _registro_cambio(reg, 400.0, [(_g(9), 1000.0), (_g(11), 400.0), (_g(12), 375.0)])
    _mov_cambio(reg, "EUR", _g(secondo), 105.0)
    if secondo == 10:
        reg.saldo("USD", _g(11), 375.0)
    e = _usd(reg)
    assert e["ok"] is True and e["scarto"] == pytest.approx(0.0)
    assert [g[1] for g in e["gambe_mancanti"]] == [-625.0]


@pytest.mark.parametrize("giorno", [9, 10, 11])
def test_cambio_con_tutte_e_due_le_gambe(reg, giorno):
    _registro_cambio(reg, 400.0, [(_g(8), 1000.0), (_g(12), 500.0)])
    _mov_cambio(reg, "USD", _g(giorno), -500.0)
    e = _usd(reg)
    assert e["ok"] is True and e["gambe_mancanti"] == []


def test_un_saldo_negativo_non_e_un_errore(reg):
    reg.saldo("EUR", D0, 5.0)
    reg.mov("EUR", date(2026, 11, 2), -12.0, "saldo")
    reg.saldo("EUR", OGGI, -7.0)
    assert _per_valuta(reg.esegui())["EUR"]["ok"] is True
