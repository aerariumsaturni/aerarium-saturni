"""Test del CANCELLO DI RICONCILIAZIONE DELLA CASSA.

Perche' serve: `guadagno = nav - nav_start - versato_netto` e' una
SOTTRAZIONE, quindi l'identita' «capitale iniziale + versato + guadagno = NAV»
non puo' non quadrare nemmeno con un `versato_netto` completamente sbagliato
(e' una tautologia).
Questo cancello e' un controllo incrociato: la cassa e' un'entita' OSSERVATA (la dichiara IBKR
negli snapshot), quindi confrontarla con la somma dei movimenti che dovrebbero
averla prodotta e' una verifica vera, non un'algebra.

Identita' verificata:
    Δcassa = versamenti + prelievi + dividendi + tasse + fee
             + acquisti + vendite + commissioni      (segni della fonte)
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from analytics.check_gate_cassa import (
    TOL_EUR_FLOOR,
    TOL_REL_VOLUME,
    cash_components,
    esegui_valuta,
    evaluate_cash_gate,
    main,
    valute_presenti,
)

SCHEMA_SQLITE = (
    Path(__file__).resolve().parents[2]
    / "connectors" / "ibkr" / "tests" / "schema_sqlite.sql"
)
sqlite3.register_adapter(Decimal, str)


# --- Confronto puro -----------------------------------------------------------

def test_identita_che_chiude_esattamente_passa():
    comp = {"versamenti": 1000.0, "acquisti": -900.0, "commissioni": -3.0,
            "dividendi": 5.0}
    r = evaluate_cash_gate(delta_cash=102.0, componenti=comp)
    assert r["spiegato"] == pytest.approx(102.0)
    assert r["residuo"] == pytest.approx(0.0)
    assert r["overall"] is True


def test_una_componente_dimenticata_fa_fallire_il_cancello():
    """La prova che il cancello serve a qualcosa: se le commissioni (30 EUR su
    3.500 EUR investiti) non venissero
    contate, il residuo sfonda la tolleranza."""
    comp = {"versamenti": 3800.0, "acquisti": -3500.0}   # -30 di commissioni assenti
    r = evaluate_cash_gate(delta_cash=270.0, componenti=comp)
    assert r["residuo"] == pytest.approx(-30.0)
    assert r["overall"] is False


def test_la_tolleranza_scala_col_volume_dei_flussi():
    """Il residuo strutturale e' la rivalutazione in EUR della cassa in valuta
    estera, che cresce col conto: una tolleranza in euro fissa invecchierebbe."""
    comp = {"versamenti": 100000.0, "acquisti": -100000.0}
    r = evaluate_cash_gate(delta_cash=0.0, componenti=comp)
    assert r["volume_lordo"] == pytest.approx(200000.0)
    assert r["tol_eur"] == pytest.approx(200000.0 * TOL_REL_VOLUME)


def test_su_volumi_minimi_vale_il_pavimento_in_euro():
    """Con pochi flussi la percentuale collasserebbe a zero e il cancello
    fallirebbe sull'arrotondamento: sotto il pavimento vince il pavimento."""
    comp = {"versamenti": 10.0}
    r = evaluate_cash_gate(delta_cash=10.0, componenti=comp)
    assert r["tol_eur"] == pytest.approx(TOL_EUR_FLOOR)


def test_il_confine_della_tolleranza_e_inclusivo():
    comp = {"versamenti": 1000.0}
    tol = max(TOL_EUR_FLOOR, 1000.0 * TOL_REL_VOLUME)
    r = evaluate_cash_gate(delta_cash=1000.0 + tol, componenti=comp)
    assert r["residuo"] == pytest.approx(tol)
    assert r["overall"] is True


# --- Componenti lette dal DB --------------------------------------------------

@pytest.fixture()
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript(SCHEMA_SQLITE.read_text(encoding="utf-8"))
    yield c
    c.close()


def _snap(conn, d: str, cash: float, stock: float = 0.0):
    conn.execute(
        "INSERT INTO net_worth_snapshots (snapshot_date, total_assets, net_worth, "
        "currency_ref, breakdown_json) VALUES (?, ?, ?, 'EUR', ?)",
        (d, cash + stock, cash + stock, '{"cash": %s, "stock": %s}' % (cash, stock)),
    )


def _account(conn, source: str, name: str) -> int:
    conn.execute(
        "INSERT INTO accounts (source, name, type) VALUES (?, ?, 'broker')",
        (source, name),
    )
    return conn.execute(
        "SELECT id FROM accounts WHERE source = ? AND name = ?", (source, name)
    ).fetchone()[0]


def _tx(conn, acc: int, d: str, amount_base, category: str, ref: str):
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "category, raw_ref) VALUES (?, ?, ?, 'EUR', ?, ?, ?)",
        (acc, d, amount_base if amount_base is not None else 0, amount_base, category, ref),
    )


def _trade(conn, acc: int, tid: str, d: str, proceeds_base, commission_base,
           *, is_fx: bool = False, settle: str | None = None):
    conn.execute(
        "INSERT INTO trades (account_id, trade_id, trade_date, settle_date, symbol, "
        "asset_category, buy_sell, quantity, currency, proceeds_base, commission_base, "
        "is_fx_conversion) VALUES (?, ?, ?, ?, 'X', 'STK', 'BUY', 1, 'EUR', ?, ?, ?)",
        (acc, tid, d, settle or d, proceeds_base, commission_base, 1 if is_fx else 0),
    )


def _scenario_base(conn) -> int:
    """Cassa 100 → 190. Movimenti: +1000 versamento, -20 prelievo, +5 dividendo,
    -1 ritenuta, -0,50 fee, -900 acquisto, +10 vendita, -3,50 commissioni.
    Somma = 90, esattamente il Δcassa: il cancello deve chiudere a zero."""
    acc = _account(conn, "ibkr", "U1")
    _snap(conn, "2025-12-31", 100.0)
    _snap(conn, "2026-06-30", 190.0)
    _tx(conn, acc, "2026-01-05", 1000.0, "deposit", "ibkr:1")
    _tx(conn, acc, "2026-02-05", -20.0, "withdrawal", "ibkr:2")
    _tx(conn, acc, "2026-03-05", 5.0, "DIVIDEND", "ibkr:3")
    _tx(conn, acc, "2026-03-05", -1.0, "DIVIDEND_TAX", "ibkr:4")
    _tx(conn, acc, "2026-04-05", -0.5, "FEE_BROKER", "ibkr:5")
    _trade(conn, acc, "T1", "2026-01-09", -900.0, -3.0)
    _trade(conn, acc, "T2", "2026-05-09", 10.0, -0.5)
    conn.commit()
    return acc


def test_le_componenti_si_leggono_dal_db_e_l_identita_chiude(conn):
    _scenario_base(conn)
    r = cash_components(conn, date(2025, 12, 31), date(2026, 6, 30), dialect="sqlite")
    assert r["cash_start"] == pytest.approx(100.0)
    assert r["cash_end"] == pytest.approx(190.0)
    assert r["delta_cash"] == pytest.approx(90.0)
    c = r["componenti"]
    assert c["versamenti"] == pytest.approx(1000.0)
    assert c["prelievi"] == pytest.approx(-20.0)
    assert c["dividendi"] == pytest.approx(5.0)
    assert c["tasse"] == pytest.approx(-1.0)
    assert c["fee"] == pytest.approx(-0.5)
    assert c["acquisti"] == pytest.approx(-900.0)
    assert c["vendite"] == pytest.approx(10.0)
    assert c["commissioni"] == pytest.approx(-3.5)
    esito = evaluate_cash_gate(r["delta_cash"], c)
    assert esito["residuo"] == pytest.approx(0.0)
    assert esito["overall"] is True


def test_le_conversioni_valutarie_non_sono_acquisti_ne_vendite(conn):
    """Una conversione EUR→USD non cambia la cassa TOTALE in euro, solo la sua
    composizione (IBKR stessa mette netCash=0 su quelle righe). Contarla fra gli
    acquisti farebbe sparire centinaia di euro dal cancello."""
    acc = _scenario_base(conn)
    _trade(conn, acc, "FX1", "2026-02-10", -50.0, 0.0, is_fx=True)
    conn.commit()
    r = cash_components(conn, date(2025, 12, 31), date(2026, 6, 30), dialect="sqlite")
    assert r["componenti"]["acquisti"] == pytest.approx(-900.0)  # la FX non entra
    assert r["n_conversioni_valutarie"] == 1
    assert r["n_operazioni"] == 2                                 # solo i titoli


def test_la_commissione_di_una_conversione_valutaria_invece_conta(conn):
    """Il cambio non muove la cassa, ma la commissione sul cambio SI': e' denaro
    che esce. Escluderla nasconderebbe un costo (ed e' un costo che IBKR applica
    sulle conversioni sopra il minimo mensile)."""
    acc = _scenario_base(conn)
    _trade(conn, acc, "FX1", "2026-02-10", -50.0, -2.0, is_fx=True)
    conn.commit()
    r = cash_components(conn, date(2025, 12, 31), date(2026, 6, 30), dialect="sqlite")
    assert r["componenti"]["commissioni"] == pytest.approx(-5.5)


def test_solo_i_movimenti_del_broker_entrano_nel_cancello(conn):
    """La cassa osservata e' quella di IBKR. Un deposito di un connettore bancario
    (Alpian) non ha contropartita in quella cassa: contarlo
    aprirebbe un residuo enorme e farebbe fallire un cancello sano."""
    _scenario_base(conn)
    banca = _account(conn, "enablebanking", "Alpian")
    _tx(conn, banca, "2026-03-15", 5000.0, "deposit", "eb:1")
    conn.commit()
    r = cash_components(conn, date(2025, 12, 31), date(2026, 6, 30), dialect="sqlite")
    assert r["componenti"]["versamenti"] == pytest.approx(1000.0)


def test_i_movimenti_fuori_finestra_non_entrano(conn):
    """La finestra e' (start, end]: `start` e' la BASE (ultimo giorno del periodo
    precedente), quindi il suo Δcassa e' gia' dentro cash_start."""
    acc = _scenario_base(conn)
    _tx(conn, acc, "2025-12-31", 777.0, "deposit", "ibkr:prima")
    _tx(conn, acc, "2026-07-01", 888.0, "deposit", "ibkr:dopo")
    _trade(conn, acc, "T0", "2025-11-01", -99.0, -1.0)
    conn.commit()
    r = cash_components(conn, date(2025, 12, 31), date(2026, 6, 30), dialect="sqlite")
    assert r["componenti"]["versamenti"] == pytest.approx(1000.0)
    assert r["componenti"]["acquisti"] == pytest.approx(-900.0)


def test_gli_importi_non_convertiti_sono_esclusi_e_contati(conn):
    """Politica del progetto: un `amount_base`/`proceeds_base` NULL (cambio
    non disponibile) NON si assume in euro. Si esclude e SI DICHIARA, altrimenti
    il cancello direbbe FAIL senza spiegare perche'."""
    acc = _scenario_base(conn)
    _tx(conn, acc, "2026-05-05", None, "deposit", "ibkr:null1")
    _trade(conn, acc, "T9", "2026-05-20", None, None)
    conn.commit()
    r = cash_components(conn, date(2025, 12, 31), date(2026, 6, 30), dialect="sqlite")
    assert r["componenti"]["versamenti"] == pytest.approx(1000.0)
    assert r["esclusi_null"]["amount_base"] == 1
    assert r["esclusi_null"]["proceeds_base"] == 1
    assert r["esclusi_null"]["commission_base"] == 1


def test_le_operazioni_non_regolate_a_fine_periodo_sono_segnalate(conn):
    """Un'operazione eseguita prima di `end` ma regolata dopo e' la causa piu'
    probabile di un residuo grande quanto un'operazione: il cancello la conta e la
    dichiara invece di lasciare chi legge a indovinare."""
    acc = _scenario_base(conn)
    _trade(conn, acc, "T8", "2026-06-29", -300.0, -3.0, settle="2026-07-02")
    conn.commit()
    r = cash_components(conn, date(2025, 12, 31), date(2026, 6, 30), dialect="sqlite")
    assert r["n_operazioni_non_regolate"] == 1


def test_start_prima_della_serie_restringe_la_finestra_al_primo_snapshot(conn):
    """Nessuna cassa osservata prima di `start`
    NON e' piu' un errore, la finestra si restringe al primo snapshot della serie e
    si dichiara. Nessuno zero implicito: la base e' la cassa osservata di quel giorno."""
    _scenario_base(conn)
    r = cash_components(conn, date(2020, 1, 1), date(2026, 6, 30), dialect="sqlite")
    assert r["cash_start_date"] == date(2025, 12, 31)
    assert r["cash_start"] == pytest.approx(100.0)


def test_serie_con_un_solo_snapshot_e_saltata_non_fallita(conn):
    acc = _account(conn, "ibkr", "U1")
    _snap(conn, "2025-12-31", 100.0)
    _tx(conn, acc, "2026-01-05", 1000.0, "deposit", "ibkr:1")
    conn.commit()
    r = cash_components(conn, date(2025, 12, 31), date(2026, 6, 30), dialect="sqlite")
    assert r["saltato"] and "meno di due snapshot" in r["saltato"]


def test_la_base_e_lo_snapshot_piu_recente_non_oltre_start(conn):
    """`start` puo' cadere in un giorno non lavorativo: si prende l'ultimo
    snapshot disponibile <= start e si DICHIARA quale data e' stata usata."""
    _scenario_base(conn)
    r = cash_components(conn, date(2026, 1, 3), date(2026, 6, 30), dialect="sqlite")
    assert r["cash_start_date"] == date(2025, 12, 31)
    assert r["cash_start"] == pytest.approx(100.0)


def test_cancellazione_e_ri_registrazione_non_gonfiano_acquisti_e_vendite(conn):
    """IBKR annulla e ri-registra un acquisto: originale
    (−200, commissione −2), cancellazione (+200, commissione 0),
    ri-registrazione (−200, commissione 0). Riga per riga, la cancellazione
    finirebbe fra le VENDITE e gli acquisti raddoppierebbero: il netto sarebbe
    giusto, ma il VOLUME LORDO (e quindi la tolleranza) si gonfierebbe di ~400 €
    senza che sia successo nulla. Si somma per operazione (`trade_id`) e si
    classifica il netto."""
    acc = _scenario_base(conn)
    for tx, pb, cb in (("C1", -200.0, -2.0), ("C2", 200.0, 0.0), ("C3", -200.0, 0.0)):
        conn.execute(
            "INSERT INTO trades (account_id, transaction_id, trade_id, trade_date, "
            "settle_date, symbol, currency, proceeds_base, commission_base, "
            "is_fx_conversion) VALUES (?, ?, 'T9', '2026-03-01', '2026-03-03', "
            "'VWCE', 'EUR', ?, ?, 0)",
            (acc, tx, pb, cb),
        )
    conn.commit()
    r = cash_components(conn, date(2025, 12, 31), date(2026, 6, 30), dialect="sqlite")
    assert r["componenti"]["acquisti"] == pytest.approx(-900.0 - 200.0)
    assert r["componenti"]["vendite"] == pytest.approx(10.0)
    assert r["componenti"]["commissioni"] == pytest.approx(-3.5 - 2.0)
    assert r["n_operazioni"] == 3   # T1, T2, T9: una volta sola


# --- per valuta, su finestra omogenea, senza conversioni ------

def _snap_v(conn, d: str, cash: float, valuta: str):
    conn.execute(
        "INSERT INTO net_worth_snapshots (snapshot_date, total_assets, net_worth, "
        "currency_ref, breakdown_json) VALUES (?, ?, ?, ?, ?)",
        (d, cash, cash, valuta, '{"cash": %s, "stock": 0}' % cash),
    )


def _scenario_due_basi(conn) -> int:
    """Serie EUR come _scenario_base (fino al 30/06) + serie CHF dal 31/03 al 30/09.
    Righe a base CHF solo dopo il 30/06: un versamento da 40 CHF il 10/07.
    NESSUNA tabella fx_rates: il cancello non deve convertire nulla."""
    acc = _scenario_base(conn)
    _snap_v(conn, "2026-03-31", 50.0, "CHF")
    _snap_v(conn, "2026-06-30", 80.0, "CHF")
    _snap_v(conn, "2026-09-30", 120.0, "CHF")
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "category, raw_ref, base_currency) VALUES (?, '2026-07-10', 40, 'CHF', 40, "
        "'deposit', 'ibkr:chf1', 'CHF')", (acc,))
    conn.commit()
    return acc


def test_valute_presenti_una_esecuzione_ciascuna(conn):
    _scenario_due_basi(conn)
    assert valute_presenti(conn) == ["CHF", "EUR"]


def test_serie_eur_ignora_le_righe_chf_dopo_la_sua_fine(conn):
    _scenario_due_basi(conn)
    r = cash_components(conn, date(2025, 12, 31), date(2026, 9, 30), dialect="sqlite",
                        valuta="EUR")
    assert (r["cash_start_date"], r["cash_end_date"]) == (date(2025, 12, 31), date(2026, 6, 30))
    assert r["vincolo_altra_base"] is None
    assert r["componenti"]["versamenti"] == pytest.approx(1000.0)   # il versamento CHF no
    assert evaluate_cash_gate(r["delta_cash"], r["componenti"])["residuo"] == pytest.approx(0.0)


def test_serie_chf_parte_dopo_l_ultima_riga_a_base_eur(conn):
    _scenario_due_basi(conn)
    r = cash_components(conn, date(2025, 12, 31), date(2026, 9, 30), dialect="sqlite",
                        valuta="CHF")
    # ultima riga a base EUR: operazione del 09/05 -> base = primo snapshot CHF >= 09/05
    assert r["vincolo_altra_base"] == date(2026, 5, 9)
    assert (r["cash_start_date"], r["cash_end_date"]) == (date(2026, 6, 30), date(2026, 9, 30))
    assert r["delta_cash"] == pytest.approx(40.0)
    assert r["componenti"]["versamenti"] == pytest.approx(40.0)
    assert sum(r["componenti"].values()) == pytest.approx(40.0)


def test_finestra_mista_degenere_e_saltata_e_dichiarata(conn, capsys):
    _scenario_due_basi(conn)
    rc = esegui_valuta(conn, date(2025, 12, 31), date(2026, 6, 30), "CHF", "sqlite")
    out = capsys.readouterr().out
    assert rc == 0
    assert "SALTATO" in out and "finestra degenere per CHF" in out
    assert "2026-05-09" in out   # il motivo dice quale riga a base EUR la blocca


def test_main_gira_per_ogni_valuta_e_stampa_la_finestra_effettiva(conn, tmp_path, capsys):
    _scenario_due_basi(conn)
    db = tmp_path / "stand-in.db"
    disco = sqlite3.connect(db)
    conn.backup(disco)
    disco.close()
    rc = main(["--start", "2025-12-31", "--end", "2026-09-30", "--sqlite", str(db)])
    out = capsys.readouterr().out
    # la serie CHF ha cassa in EUR e NESSUNA posizione a base CHF (mai cambi IBKR):
    # e' il N/A permanente della riserva 4, scaduto da tempo → FAIL dichiarato (exit 1)
    assert rc == 1
    assert "N/A scaduto: i tassi IBKR a base CHF dovevano esserci dal" in out
    assert "serie CHF" in out and "serie EUR" in out
    assert out.count("Finestra richiesta: 2025-12-31 → 2026-09-30\nFinestra effettiva:") == 2
    assert "base spostata dopo l'ultima riga a base ≠ CHF del 2026-05-09" in out
    assert "EUR (Δ" in out and "CHF (Δ" in out


# --- Traduzione ai cambi IBKR  ----

def _scenario_traduzione(conn, *, posizioni_alla_base: bool = True, fee_dimenticata: bool = False,
                         snapshot_prima: bool = False) -> int:
    """Conto a base CHF con cassa in EUR e USD (importi sintetici).
    01/10: versamento 100 EUR (93 CHF al cambio IBKR 0,93) → cassa 93,00 CHF.
    05/10: dividendo 10 USD (8,00 CHF a 0,80).
    08/10: cassa = 100 EUR × 0,94 + 10 USD × 0,82 = 102,20 CHF.
    Δcassa 9,20 − movimenti 8,00 = residuo 1,20 (> 1,00): e' solo traduzione FX
    (100 × 0,01 + 10 × 0,02). Con `fee_dimenticata` IBKR ha addebitato 2 EUR di fee
    (cassa 100,32) che nel DB non ci sono: un movimento mancante."""
    acc = _account(conn, "ibkr", "U1")
    if snapshot_prima:
        _snap_v(conn, "2026-09-30", 0.0, "CHF")
    _snap_v(conn, "2026-10-01", 93.0, "CHF")
    _snap_v(conn, "2026-10-08", 100.32 if fee_dimenticata else 102.2, "CHF")
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "category, raw_ref, base_currency) VALUES (?, '2026-10-01', 100, 'EUR', 93, "
        "'deposit', 'ibkr:t1', 'CHF')", (acc,))
    conn.execute(
        "INSERT INTO transactions (account_id, date, amount, currency, amount_base, "
        "category, raw_ref, base_currency) VALUES (?, '2026-10-05', 10, 'USD', 8, "
        "'DIVIDEND', 'ibkr:t2', 'CHF')", (acc,))

    def pos(d, sym, ccy, fx):
        conn.execute(
            "INSERT INTO positions (account_id, symbol, quantity, market_value, "
            "market_value_base, fx_rate, currency, as_of_date, base_currency) "
            "VALUES (?, ?, 1, 10, ?, ?, ?, ?, 'CHF')", (acc, sym, 10 * fx, fx, ccy, d))
    if posizioni_alla_base:
        pos("2026-10-01", "AAA", "EUR", 0.93)
        pos("2026-10-01", "BBB", "USD", 0.81)
    pos("2026-10-08", "AAA", "EUR", 0.94)
    pos("2026-10-08", "BBB", "USD", 0.82)
    conn.commit()
    return acc


def _gira(conn, start, end, capsys, oggi=date(2026, 10, 10)):
    rc = esegui_valuta(conn, date.fromisoformat(start), date.fromisoformat(end), "CHF", "sqlite",
                       oggi=oggi)
    return rc, capsys.readouterr().out


def test_traduzione_ai_cambi_ibkr_spiega_il_residuo_e_passa(conn, capsys):
    _scenario_traduzione(conn)
    rc, out = _gira(conn, "2026-10-01", "2026-10-08", capsys)
    assert rc == 0
    assert "residuo PRIMA della traduzione: +1.2000 CHF" in out
    assert "traduzione (cambi IBKR):        +1.2000 CHF" in out
    assert "residuo DOPO la traduzione:     +0.0000 CHF" in out
    assert "✅ PASS (dopo la traduzione ai cambi IBKR)" in out
    # nessuna tabella fx_rates nella fixture: la riga BCE informativa non compare
    assert "fixing BCE" not in out


def test_traduzione_controprova_movimento_mancante_fallisce(conn, capsys):
    _scenario_traduzione(conn, fee_dimenticata=True)
    rc, out = _gira(conn, "2026-10-01", "2026-10-08", capsys)
    assert rc == 1
    assert "residuo DOPO la traduzione:     -1.8800 CHF" in out
    assert "❌ FAIL" in out


def test_traduzione_non_applicabile_senza_cambi_ibkr_alla_base_exit_0(conn, capsys):
    """Base senza posizioni a base CHF: niente cambi IBKR → NON APPLICABILE, exit 0
    (il job non diventa rosso), con il motivo, la prima data utile e il
    residuo prima della traduzione dichiarato come NON verificato."""
    _scenario_traduzione(conn, posizioni_alla_base=False)
    rc, out = _gira(conn, "2026-10-01", "2026-10-08", capsys)
    assert rc == 0
    assert "NON APPLICABILE" in out
    assert "dal 2026-10-08" in out and ">= 2026-10-08" in out
    assert "NON verificato: non e' un PASS" in out
    assert "✅ PASS" not in out


def test_base_senza_valuta_estera_in_cassa_non_chiede_cambi(conn, capsys):
    """Al 30/09 la cassa e' vuota: non c'e' nulla da tradurre, la base resta li'."""
    _scenario_traduzione(conn, snapshot_prima=True)
    rc, out = _gira(conn, "2026-09-30", "2026-10-08", capsys)
    assert rc == 0 and "base spostata" not in out
    assert "residuo DOPO la traduzione:     +0.0000 CHF" in out


def test_traduzione_sposta_la_base_al_primo_snapshot_con_cambi_ibkr(conn, capsys):
    """Base del 01/10 senza posizioni (niente cambi IBKR); il 03/10 c'e' uno snapshot con
    le posizioni: la finestra verificata parte da li' e lo dichiara."""
    acc = _scenario_traduzione(conn, posizioni_alla_base=False)
    _snap_v(conn, "2026-10-03", 93.5, "CHF")        # 100 EUR × 0,935
    conn.execute(
        "INSERT INTO positions (account_id, symbol, quantity, market_value, market_value_base, "
        "fx_rate, currency, as_of_date, base_currency) VALUES (?, 'AAA', 1, 10, 9.35, 0.935, "
        "'EUR', '2026-10-03', 'CHF')", (acc,))
    conn.commit()
    rc, out = _gira(conn, "2026-10-01", "2026-10-08", capsys)
    assert rc == 0
    assert "base spostata dal 2026-10-01 al 2026-10-03" in out
    # la riga della richiesta mostra la finestra CHIESTA, l'effettiva sta a parte
    assert "Finestra richiesta: 2026-10-01 → 2026-10-08" in out
    assert "Finestra effettiva: base 2026-10-03 → fine 2026-10-08" in out
    assert "residuo PRIMA della traduzione: +0.7000 CHF" in out
    assert "residuo DOPO la traduzione:     +0.0000 CHF" in out


def test_cassa_tutta_nella_valuta_della_serie_nessuna_traduzione(conn, capsys):
    _scenario_base(conn)
    rc = esegui_valuta(conn, date(2025, 12, 31), date(2026, 3, 31), "EUR", "sqlite")
    out = capsys.readouterr().out
    assert rc == 0 and "TRADUZIONE" not in out


def test_non_applicabile_scade_dopo_14_giorni_e_diventa_fail(conn, capsys):
    """Riserva 4: un N/A permanente non deve restare verde. Prima data con cambi IBKR
    = 08/10: fino al 22/10 incluso exit 0, dal 23/10 FAIL con il messaggio di scadenza."""
    _scenario_traduzione(conn, posizioni_alla_base=False)
    rc, out = _gira(conn, "2026-10-01", "2026-10-08", capsys, oggi=date(2026, 10, 22))
    assert rc == 0 and "exit 0 fino al 2026-10-22" in out
    rc, out = _gira(conn, "2026-10-01", "2026-10-08", capsys, oggi=date(2026, 10, 23))
    assert rc == 1
    assert "N/A scaduto: i tassi IBKR a base CHF dovevano esserci dal 2026-10-08" in out
