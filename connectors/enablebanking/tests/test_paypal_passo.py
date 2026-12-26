"""passo `paypal` dell'ingest e CLI `marca`, su SQLite.

Registro SINTETICO: conto Revolut EUR con una riga «PAYPAL *…» gemella del primo movimento
PayPal della fixture; gli altri 4 movimenti PayPal BOOK non hanno gemella e maturano.
Si verifica: promozione con lo stesso raw_ref e il formato EB, idempotenza (2° run =
checksum identico), righe `carta` mai in transactions, `marca saldo→carta` che cancella SOLO
la riga promossa e la riporta nel log, `marca carta→saldo` che la promuove.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from connectors.enablebanking import paypal as passo_mod
from connectors.enablebanking.db import DIALECT_SQLITE, write_normalized
from connectors.enablebanking.normalize import NormalizedData, aggiungi_conto, normalize_conto
from connectors.enablebanking.tests import paypal_fixture as pp

SCHEMA_SQLITE = Path(__file__).resolve().parent / "schema_sqlite.sql"
sqlite3.register_adapter(Decimal, str)

FETCH = date(2026, 6, 10)
OGGI = date(2026, 6, 30)
R_USD = 1.25


@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    d = date(2026, 5, 1)
    while d <= OGGI:
        c.execute("INSERT INTO fx_rates (currency, date, rate_to_eur) VALUES ('USD', ?, ?)",
                  (d.isoformat(), R_USD))
        d += timedelta(days=1)
    for nome, ist in (("rev-eur", "Revolut"), ("buddy", "Buddy Bank")):
        c.execute("INSERT INTO accounts (source, name, type, currency, institution, ultimo_fetch) "
                  "VALUES ('enablebanking', ?, 'bank', 'EUR', ?, ?)", (nome, ist, OGGI.isoformat()))
    rev = c.execute("SELECT id FROM accounts WHERE name = 'rev-eur'").fetchone()[0]
    # gemella del movimento PayPal PPREF…01 (-10,00 EUR del 2026-06-01), +1 giorno
    c.execute("INSERT INTO transactions (account_id, date, amount, currency, amount_base, fx_rate, "
              "counterparty, description, category, raw_ref, base_currency) VALUES "
              "(?, '2026-06-02', -10.00, 'EUR', -10.00, 1.0, 'PAYPAL *NEGOZIOFINTO', NULL, "
              "'CARD_PAYMENT', 'eb:rev-1', 'EUR')", (rev,))
    # una riga bancaria qualunque, mai toccata
    c.execute("INSERT INTO transactions (account_id, date, amount, currency, amount_base, fx_rate, "
              "counterparty, description, category, raw_ref, base_currency) VALUES "
              "(?, '2026-06-04', -3.00, 'EUR', -3.00, 1.0, 'BAR FINTO', NULL, "
              "'CARD_PAYMENT', 'eb:rev-2', 'EUR')", (rev,))
    data = NormalizedData()
    aggiungi_conto(data, normalize_conto(pp.details(), pp.balances(), pp.transactions(), FETCH))
    write_normalized(c, data, dialect=DIALECT_SQLITE)
    yield c
    c.close()


def _passo(conn, oggi=OGGI):
    return passo_mod.passo(conn, DIALECT_SQLITE, oggi=oggi)


def _stati(conn) -> dict[str, str]:
    return dict(conn.execute("SELECT raw_ref, stato FROM paypal_movimenti"))


def _checksum(conn) -> str:
    h = hashlib.md5()
    for q in ("SELECT id, account_id, date, amount, currency, amount_base, fx_rate, counterparty, "
              "description, category, raw_ref, base_currency FROM transactions ORDER BY id",
              "SELECT id, raw_ref, stato, gemella_tx_id, metodo, promossa_tx_id, valutata_il, "
              "segnalazione FROM paypal_movimenti ORDER BY id"):
        for r in conn.execute(q):
            h.update(repr(r).encode())
    return h.hexdigest()


def test_promozione_dei_movimenti_dal_saldo(conn):
    r = _passo(conn)
    assert r["carta"] == 1 and r["saldo"] == 4 and r["in_attesa"] == 0
    stati = _stati(conn)
    assert stati["eb:hash-paypal-sintetico-0001:PPREF0000000001"] == "carta"
    promossi = conn.execute(
        "SELECT t.raw_ref, t.amount, t.currency, t.amount_base, t.category, t.counterparty, "
        "t.base_currency, a.institution, a.currency FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id WHERE a.institution = 'PayPal' "
        "ORDER BY t.raw_ref").fetchall()
    assert [p[0] for p in promossi] == [f"eb:hash-paypal-sintetico-0001:PPREF000000000{i}" for i in (2, 3, 4, 5)]
    usd = next(p for p in promossi if p[0] == "eb:hash-paypal-sintetico-0001:PPREF0000000003")
    assert float(usd[1]) == pytest.approx(-7.5) and usd[2] == "USD"
    assert float(usd[3]) == pytest.approx(-7.5 / R_USD)          # base EUR via BCE
    assert usd[4] == "PAYMENT/PAYMENT" and usd[5] == "Shop Finto US"
    assert all(p[6] == "EUR" and p[7] == "PayPal" and p[8] == p[2] for p in promossi)
    # promossa_tx_id punta alla riga creata
    for raw_ref, tx_id in conn.execute(
            "SELECT p.raw_ref, p.promossa_tx_id FROM paypal_movimenti p WHERE stato = 'saldo'"):
        assert conn.execute("SELECT raw_ref FROM transactions WHERE id = ?",
                            (tx_id,)).fetchone()[0] == raw_ref


def test_righe_carta_mai_in_transactions(conn):
    _passo(conn)
    n = conn.execute("SELECT count(*) FROM transactions WHERE raw_ref IN "
                     "(SELECT raw_ref FROM paypal_movimenti WHERE stato = 'carta')").fetchone()[0]
    assert n == 0


def test_secondo_run_checksum_identico(conn):
    _passo(conn)
    prima = _checksum(conn)
    r2 = _passo(conn)
    assert _checksum(conn) == prima
    assert r2["promossi"] == 0


def test_prima_della_maturazione_restano_in_attesa(conn):
    r = _passo(conn, oggi=date(2026, 6, 12))
    assert r["carta"] == 1 and r["saldo"] == 0
    assert conn.execute("SELECT count(*) FROM transactions").fetchone()[0] == 2


def test_banca_ferma_blocca_la_maturazione(conn):
    conn.execute("UPDATE accounts SET ultimo_fetch = '2026-06-05' WHERE institution = 'Buddy Bank'")
    r = _passo(conn)
    assert r["saldo"] == 0 and r["in_attesa"] == 4


def test_fonti_da_env(conn, monkeypatch):
    # solo Buddy come fonte: la gemella Revolut non conta più -> anche PPREF1 matura
    monkeypatch.setenv("FONTI_CARTA_PAYPAL", "Buddy Bank")
    r = _passo(conn)
    assert r["carta"] == 0 and r["saldo"] == 5


def test_fonti_senza_env_sono_le_banche_collegate_tranne_paypal(conn, monkeypatch):
    monkeypatch.delenv("FONTI_CARTA_PAYPAL", raising=False)
    assert passo_mod.fonti_carta_paypal() == ()
    conn.execute("INSERT INTO accounts (source, name, type, currency, institution) "
                 "VALUES ('enablebanking', 'pp', 'bank', 'EUR', 'PayPal')")
    fonti = passo_mod.fonti_dai_conti(conn.cursor(), DIALECT_SQLITE)
    assert fonti == ("Buddy Bank", "Revolut")


def test_marca_saldo_carta_cancella_solo_la_riga_promossa(conn, caplog):
    _passo(conn)
    n_prima = conn.execute("SELECT count(*) FROM transactions").fetchone()[0]
    altre_prima = conn.execute(
        "SELECT * FROM transactions WHERE raw_ref <> 'eb:hash-paypal-sintetico-0001:PPREF0000000002' ORDER BY id").fetchall()
    with caplog.at_level("INFO"):
        esito = passo_mod.marca(conn, DIALECT_SQLITE, "eb:hash-paypal-sintetico-0001:PPREF0000000002", "carta", conferma=True)
    assert esito["cancellata"] is not None
    assert conn.execute("SELECT count(*) FROM transactions").fetchone()[0] == n_prima - 1
    assert conn.execute("SELECT * FROM transactions ORDER BY id").fetchall() == altre_prima
    riga = conn.execute("SELECT stato, metodo, promossa_tx_id FROM paypal_movimenti "
                        "WHERE raw_ref = 'eb:hash-paypal-sintetico-0001:PPREF0000000002'").fetchone()
    assert riga == ("carta", "manuale", None)
    # backup della riga cancellata nel log
    assert "eb:hash-paypal-sintetico-0001:PPREF0000000002" in caplog.text and "BACKUP" in caplog.text
    backup = json.loads(caplog.text.split("BACKUP ", 1)[1].splitlines()[0])
    assert backup["raw_ref"] == "eb:hash-paypal-sintetico-0001:PPREF0000000002"
    # Privacy: nel log niente controparte né descrizione (restano nell'anticamera)
    assert "Amico Finto" not in caplog.text
    assert backup["counterparty"] == passo_mod.OMESSO_NEL_LOG


def test_marca_saldo_carta_senza_conferma_non_cancella(conn):
    _passo(conn)
    n = conn.execute("SELECT count(*) FROM transactions").fetchone()[0]
    with pytest.raises(passo_mod.ConfermaMancante):
        passo_mod.marca(conn, DIALECT_SQLITE, "eb:hash-paypal-sintetico-0001:PPREF0000000002", "carta", conferma=False)
    assert conn.execute("SELECT count(*) FROM transactions").fetchone()[0] == n


def test_marca_carta_saldo_promuove(conn):
    _passo(conn)
    passo_mod.marca(conn, DIALECT_SQLITE, "eb:hash-paypal-sintetico-0001:PPREF0000000001", "saldo", conferma=True)
    riga = conn.execute("SELECT stato, metodo, gemella_tx_id, promossa_tx_id FROM paypal_movimenti "
                        "WHERE raw_ref = 'eb:hash-paypal-sintetico-0001:PPREF0000000001'").fetchone()
    assert riga[0] == "saldo" and riga[1] == "manuale" and riga[2] is None and riga[3] is not None
    assert conn.execute("SELECT count(*) FROM transactions WHERE raw_ref = "
                        "'eb:hash-paypal-sintetico-0001:PPREF0000000001'").fetchone()[0] == 1
    # il passo successivo non la rimette a carta e, essendo una decisione manuale, non la
    # segnala come «gemella tardiva» della riga bancaria che l'utente ha scartato
    _passo(conn)
    riga = conn.execute("SELECT stato, segnalazione FROM paypal_movimenti "
                        "WHERE raw_ref = 'eb:hash-paypal-sintetico-0001:PPREF0000000001'").fetchone()
    assert riga == ("saldo", None)


def test_marca_raw_ref_sconosciuto(conn):
    with pytest.raises(LookupError):
        passo_mod.marca(conn, DIALECT_SQLITE, "eb:nessuno", "saldo", conferma=True)


def test_gemella_tardiva_registrata_e_riga_intatta(conn):
    _passo(conn)
    pk = conn.execute("SELECT id FROM accounts WHERE name = 'rev-eur'").fetchone()[0]
    conn.execute("INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
                 "fx_rate, counterparty, category, raw_ref, base_currency) VALUES "
                 "(?, '2026-06-05', 25.00, 'EUR', 25.00, 1.0, 'PAYPAL EUROPE', 'TRANSFER', "
                 "'eb:rev-tardiva', 'EUR')", (pk,))
    conn.commit()
    n = conn.execute("SELECT count(*) FROM transactions").fetchone()[0]
    r = _passo(conn)
    assert r["gemelle_tardive"] == 1
    riga = conn.execute("SELECT stato, segnalazione, segnalazione_tx_id FROM paypal_movimenti "
                        "WHERE raw_ref = 'eb:hash-paypal-sintetico-0001:PPREF0000000002'").fetchone()
    tardiva = conn.execute("SELECT id FROM transactions WHERE raw_ref = 'eb:rev-tardiva'").fetchone()
    assert riga == ("saldo", "gemella_tardiva", tardiva[0])
    assert conn.execute("SELECT count(*) FROM transactions").fetchone()[0] == n


def test_importa_storico_da_file(tmp_path):
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    files = {}
    for nome, payload in (("details", pp.details()), ("balances", pp.balances()),
                          ("transactions", pp.transactions()["transactions"])):
        f = tmp_path / f"{nome}.json"
        f.write_text(json.dumps(payload))
        files[nome] = f
    counts = passo_mod.importa(c, DIALECT_SQLITE, files["details"], files["balances"],
                               files["transactions"], data_fetch=FETCH)
    assert counts["anticamera"] == 5 and counts["transactions"] == 0
    assert c.execute("SELECT count(*) FROM accounts WHERE institution = 'PayPal'").fetchone()[0] == 2


def test_parametri_da_env(monkeypatch):
    monkeypatch.delenv("PAYPAL_TOLLERANZA_CAMBIO", raising=False)
    monkeypatch.delenv("PAYPAL_FINESTRA_GIORNI", raising=False)
    monkeypatch.delenv("PAYPAL_MATURAZIONE_GIORNI", raising=False)
    assert passo_mod.parametri_da_env() == {}
    monkeypatch.setenv("PAYPAL_TOLLERANZA_CAMBIO", "0.05")
    monkeypatch.setenv("PAYPAL_FINESTRA_GIORNI", "7")
    monkeypatch.setenv("PAYPAL_MATURAZIONE_GIORNI", "12")
    assert passo_mod.parametri_da_env() == {"tolleranza_cambio": 0.05, "finestra_giorni": 7,
                                            "maturazione_giorni": 12}


def test_parametri_da_env_non_validi_si_ignorano(monkeypatch, caplog):
    monkeypatch.setenv("PAYPAL_TOLLERANZA_CAMBIO", "tanto")
    monkeypatch.setenv("PAYPAL_FINESTRA_GIORNI", "-1")
    assert passo_mod.parametri_da_env() == {}
    assert "PAYPAL_TOLLERANZA_CAMBIO" in caplog.text


def test_passo_usa_la_finestra_da_env(conn, monkeypatch):
    # la gemella spostata a +8 giorni: con la finestra predefinita (7) non vale, con 9 sì
    conn.execute("UPDATE transactions SET date = '2026-06-09' WHERE raw_ref = 'eb:rev-1'")
    conn.commit()
    monkeypatch.setenv("PAYPAL_FINESTRA_GIORNI", "9")
    assert _passo(conn)["carta"] == 1


def test_passo_finestra_predefinita_7_giorni(conn):
    conn.execute("UPDATE transactions SET date = '2026-06-09' WHERE raw_ref = 'eb:rev-1'")
    conn.commit()
    assert _passo(conn)["carta"] == 0


def _altro_conto(conn, nome, ultimo_fetch, istituto="Revolut", valuta="USD"):
    conn.execute("INSERT INTO accounts (source, name, type, currency, institution, ultimo_fetch) "
                 "VALUES ('enablebanking', ?, 'bank', ?, ?, ?)", (nome, valuta, istituto, ultimo_fetch))
    conn.commit()


def test_guardia_conto_carta_fermo_blocca_anche_se_altro_sottoconto_e_aggiornato(conn):
    # il conto Revolut con le righe «PAYPAL» (la carta) è stato saltato dal 05/06; un altro
    # sottoconto Revolut è aggiornato a oggi: la banca NON va considerata fresca
    conn.execute("UPDATE accounts SET ultimo_fetch = '2026-06-05' WHERE name = 'rev-eur'")
    _altro_conto(conn, "rev-usd", OGGI.isoformat())
    r = _passo(conn)
    assert r["saldo"] == 0 and r["in_attesa"] == 4


def test_guardia_sottoconto_dormiente_senza_paypal_non_blocca(conn):
    # un sottoconto Revolut fermo da anni (es. JPY) senza righe «PAYPAL» non conta
    _altro_conto(conn, "rev-jpy", "2023-02-14", valuta="JPY")
    r = _passo(conn)
    assert r["saldo"] == 4


def test_un_conto_carta_chiuso_non_blocca(conn):
    from connectors.enablebanking import closed

    [(carta,)] = conn.execute("SELECT id FROM accounts WHERE name = 'rev-eur'").fetchall()
    conn.execute("INSERT INTO balances (account_id, balance, currency, as_of_date, base_currency) "
                 "VALUES (?, 5, 'EUR', '2026-06-01', 'EUR')", (carta,))
    _altro_conto(conn, "rev-usd", OGGI.isoformat())
    closed.close(conn, [carta], date(2026, 6, 5))
    assert _passo(conn)["saldo"] == 4


def test_freschezza_per_conto_carta_e_ripiego_per_banca(conn):
    from connectors.enablebanking.db import DIALECT_SQLITE as SQ
    conn.execute("UPDATE accounts SET ultimo_fetch = '2026-06-20' WHERE name = 'rev-eur'")
    _altro_conto(conn, "rev-usd", "2026-06-29")
    f = passo_mod.freschezza_fonti(conn.cursor(), SQ, ("Buddy Bank", "Revolut"))
    assert f["Revolut"] == date(2026, 6, 20)          # solo il conto con righe PAYPAL
    assert f["Buddy Bank"] == OGGI                     # nessuna riga PAYPAL: regola per banca


class _CursorePsycopg:
    """Avvolge un cursore SQLite imponendo la regola dei segnaposto di psycopg (`%` letterale
    vietato nelle query con parametri), che SQLite da solo non impone."""

    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql, params=()):
        if params:
            import re
            resto = re.sub(r"%[sbt]", "", sql)
            assert "%" not in resto, f"'%' letterale in una query con parametri: {sql}"
            sql = sql.replace("%s", "?")
        return self._cur.execute(sql, params)

    def __getattr__(self, nome):
        return getattr(self._cur, nome)


def test_query_della_guardia_valide_per_psycopg(conn):
    from connectors.enablebanking.db import DIALECT_POSTGRES
    cur = _CursorePsycopg(conn.cursor())
    f = passo_mod.freschezza_fonti(cur, DIALECT_POSTGRES, ("Buddy Bank", "Revolut"))
    assert set(f) == {"Buddy Bank", "Revolut"}
    righe = passo_mod.carica_righe_banca(cur, DIALECT_POSTGRES, ("Revolut",), date(2026, 6, 1),
                                         date(2026, 6, 30))
    assert len(righe) == 2


# --- pagamento misto e cambi -------------------------------------------------------------------

MISTO = "eb:hash-paypal-sintetico-0001:PPREF0000000001"      # -10,00 EUR del 2026-06-01


def _rendi_misto(conn, saldo="2.50", carta="-7.50") -> int:
    pk = conn.execute("SELECT id FROM accounts WHERE institution = 'PayPal' AND currency = 'EUR'"
                      ).fetchone()[0]
    conn.execute("INSERT INTO balances (account_id, balance, currency, as_of_date, base_currency) "
                 "VALUES (?, ?, 'EUR', '2026-05-31', 'EUR')", (pk, saldo))
    conn.execute("UPDATE transactions SET amount = ?, amount_base = ? WHERE raw_ref = 'eb:rev-1'",
                 (carta, carta))
    conn.commit()
    return conn.execute("SELECT id FROM transactions WHERE raw_ref = 'eb:rev-1'").fetchone()[0]


def _promossa(conn, raw_ref=MISTO):
    r = conn.execute("SELECT amount, amount_base FROM transactions WHERE raw_ref = ?",
                     (raw_ref,)).fetchone()
    return r and tuple(float(x) for x in r)


def test_pagamento_misto_promuove_solo_la_parte_dal_saldo(conn):
    carta = _rendi_misto(conn)
    _passo(conn)
    assert _promossa(conn) == (-2.5, -2.5)
    assert conn.execute("SELECT stato, metodo, gemella_tx_id FROM paypal_movimenti "
                        "WHERE raw_ref = ?", (MISTO,)).fetchone() == ("saldo", "esatto", carta)
    prima = _checksum(conn)
    _passo(conn)
    assert _checksum(conn) == prima


def test_marca_misto_corregge_una_riga_gia_promossa_per_intero(conn):
    carta = _rendi_misto(conn, saldo="50")          # il saldo bastava: matura per intero
    _passo(conn)
    assert _promossa(conn) == (-10.0, -10.0)
    conn.execute("UPDATE transactions SET category = 'Svago' WHERE raw_ref = ?", (MISTO,))
    with pytest.raises(passo_mod.ConfermaMancante):
        passo_mod.marca(conn, DIALECT_SQLITE, MISTO, "saldo", conferma=False, gemella_tx_id=carta)
    assert _promossa(conn) == (-10.0, -10.0)
    for _ in range(2):                              # rifarlo non cambia nulla
        passo_mod.marca(conn, DIALECT_SQLITE, MISTO, "saldo", conferma=True, gemella_tx_id=carta)
        assert _promossa(conn) == (-2.5, -2.5)
    assert conn.execute("SELECT category FROM transactions WHERE raw_ref = ?",
                        (MISTO,)).fetchone() == ("Svago",)
    _passo(conn)
    assert _promossa(conn) == (-2.5, -2.5)
    # e si torna indietro
    passo_mod.marca(conn, DIALECT_SQLITE, MISTO, "saldo", conferma=True)
    assert _promossa(conn) == (-10.0, -10.0)
    assert conn.execute("SELECT gemella_tx_id FROM paypal_movimenti WHERE raw_ref = ?",
                        (MISTO,)).fetchone() == (None,)


def test_marca_misto_rifiuta_una_riga_che_non_puo_esserlo(conn):
    _rendi_misto(conn, saldo="50")
    _passo(conn)
    altra = conn.execute("SELECT id FROM transactions WHERE raw_ref LIKE '%PPREF0000000002'").fetchone()[0]
    for gemella, errore in ((altra, ValueError), (99999, LookupError)):
        with pytest.raises(errore):
            passo_mod.marca(conn, DIALECT_SQLITE, MISTO, "saldo", conferma=True,
                            gemella_tx_id=gemella)
    assert _promossa(conn) == (-10.0, -10.0)


def test_un_cambio_dentro_paypal_non_e_un_entrata(conn):
    ref = "eb:hash-paypal-sintetico-0001:PPREF0000000002"
    conn.execute("UPDATE paypal_movimenti SET bank_transaction_code = 'PAYMENT/CURRENCY_TRANSFER' "
                 "WHERE raw_ref = ?", (ref,))
    _passo(conn)
    assert conn.execute("SELECT category FROM transactions WHERE raw_ref = ?",
                        (ref,)).fetchone() == ("EXCHANGE",)
    # vale anche per uno promosso da una versione che non lo sapeva
    conn.execute("UPDATE transactions SET category = 'PAYMENT/CURRENCY_TRANSFER' "
                 "WHERE raw_ref = ?", (ref,))
    _passo(conn)
    assert conn.execute("SELECT category, count(*) FROM transactions WHERE category = 'EXCHANGE'"
                        ).fetchone() == ("EXCHANGE", 1)
