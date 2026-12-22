"""Cancello della vista in valuta: PASS sul registro sano,
FAIL con un fixing CHF manomesso (controprova)."""

from __future__ import annotations

import pytest

from analytics import check_gate_valuta as g
from api import queries as q
from api.tests import valuta_fixture as fx


@pytest.fixture()
def conn(monkeypatch):
    fx.congela_oggi(monkeypatch)
    c = fx.build_conn()
    # la fixture ha movimenti bancari CHF con amount_base al cambio "IBKR" 0,9290
    # (non BCE): li riallineo al BCE del giorno, come fa il backfill ECB
    for tid, d, amt in c.execute(
        "SELECT t.id, t.date, t.amount FROM transactions t JOIN accounts a "
        "ON a.id=t.account_id WHERE a.source='enablebanking' AND t.currency='CHF'"
    ).fetchall():
        r = c.execute("SELECT rate_to_eur FROM fx_rates WHERE currency='CHF' AND date<=? "
                      "ORDER BY date DESC LIMIT 1", (d,)).fetchone()[0]
        c.execute("UPDATE transactions SET amount_base=? WHERE id=?",
                  (round(float(amt) / float(r), 4), tid))
    c.commit()
    yield c
    c.close()


def _esito(conn):
    controlli = g.esegui(conn, "CHF", oggi=fx.OGGI)
    return controlli, all(c["ok"] for c in controlli)


def test_pass_sul_registro_sano(conn):
    controlli, ok = _esito(conn)
    assert ok, [c for c in controlli if not c["ok"]]
    nomi = {c["nome"] for c in controlli}
    assert {"nav_per_fixing", "twr_xirr_indipendente", "versato_indipendente",
            "allocazione_ricalcolo", "allocazione_somma_100", "allocazione_fra_viste",
            "liquidita_somma", "fixing_vs_registro",
            "fixing_senza_salti", "fixing_fresco"} <= nomi


def test_controprova_fixing_manomesso_fallisce(conn):
    # +8% sui fixing CHF di febbraio: salto a inizio e fine mese + registro incoerente
    conn.execute("UPDATE fx_rates SET rate_to_eur = rate_to_eur * 1.08 "
                 "WHERE currency='CHF' AND date BETWEEN '2026-02-01' AND '2026-02-28'")
    conn.commit()
    controlli, ok = _esito(conn)
    assert not ok
    falliti = {c["nome"] for c in controlli if not c["ok"]}
    assert "fixing_senza_salti" in falliti
    assert "fixing_vs_registro" in falliti


def test_fixing_fermo_fallisce(conn):
    conn.execute("DELETE FROM fx_rates WHERE currency='CHF' AND date > '2026-03-01'")
    conn.commit()
    controlli, ok = _esito(conn)
    assert not ok
    assert "fixing_fresco" in {c["nome"] for c in controlli if not c["ok"]}


def test_main_exit_code(conn, capsys):
    assert g.main(["--ccy", "CHF"], conn=conn, oggi=fx.OGGI) == 0
    assert "PASS" in capsys.readouterr().out
    conn.execute("UPDATE fx_rates SET rate_to_eur = rate_to_eur * 1.08 "
                 "WHERE currency='CHF' AND date BETWEEN '2026-02-01' AND '2026-02-28'")
    assert g.main(["--ccy", "CHF"], conn=conn, oggi=fx.OGGI) == 1
    assert "FAIL" in capsys.readouterr().out


# --- (a) nativa-prima e (d) coerenza fra serie ----------------

def _aggiungi_serie_chf(conn, scarto_rel: float = 0.001, giorni: int = 20) -> list[str]:
    """Serie CHF «di IBKR» sulle ultime `giorni` date: NAV_EUR x R(CHF) x (1+scarto),
    cioe' il cambio IBKR che differisce di poco dal fixing BCE (sintetico)."""
    date_eur = [r[0] for r in conn.execute(
        "SELECT snapshot_date FROM net_worth_snapshots WHERE currency_ref='EUR' "
        "ORDER BY snapshot_date DESC LIMIT ?", (giorni,))]
    for d in date_eur:
        nav_eur = conn.execute("SELECT net_worth FROM net_worth_snapshots WHERE "
                               "snapshot_date=? AND currency_ref='EUR'", (d,)).fetchone()[0]
        r = conn.execute("SELECT rate_to_eur FROM fx_rates WHERE currency='CHF' AND date<=? "
                         "ORDER BY date DESC LIMIT 1", (d,)).fetchone()[0]
        nav_chf = round(float(nav_eur) * float(r) * (1 + scarto_rel), 4)
        conn.execute("INSERT INTO net_worth_snapshots (snapshot_date, total_assets, "
                     "net_worth, currency_ref) VALUES (?, ?, ?, 'CHF')", (d, nav_chf, nav_chf))
    conn.commit()
    return date_eur


def test_registro_tutto_eur_d_e_vacuo_e_gli_altri_invariati(conn):
    controlli, ok = _esito(conn)
    # 8 controlli della prima versione (l'allocazione ora e' in tre: ricalcolo, somma, fra viste)
    # + (d)
    assert ok and len(controlli) == 11
    d = next(c for c in controlli if c["nome"] == "coerenza_fra_serie")
    assert "nessuna data con due serie" in d["dettaglio"]


def test_due_serie_con_scarti_sotto_soglia_pass(conn):
    _aggiungi_serie_chf(conn, scarto_rel=0.001)
    controlli, ok = _esito(conn)
    assert ok, [c for c in controlli if not c["ok"]]
    d = next(c for c in controlli if c["nome"] == "coerenza_fra_serie")
    assert "20 date con due serie" in d["dettaglio"]


def test_controprova_snapshot_chf_manomesso_del_2_per_cento_fallisce(conn):
    date_chf = _aggiungi_serie_chf(conn, scarto_rel=0.001)
    conn.execute("UPDATE net_worth_snapshots SET net_worth = net_worth * 1.02, "
                 "total_assets = total_assets * 1.02 "
                 "WHERE currency_ref='CHF' AND snapshot_date=?", (date_chf[5],))
    conn.commit()
    controlli, ok = _esito(conn)
    assert not ok
    falliti = {c["nome"] for c in controlli if not c["ok"]}
    assert falliti == {"coerenza_fra_serie"}


def test_a_serve_la_riga_nativa_chf_quando_esiste(conn):
    """(a) : in vista CHF il NAV a t1 e' la riga CHF di IBKR, non EUR x fixing."""
    date_chf = _aggiungi_serie_chf(conn, scarto_rel=0.001)
    t1 = max(date_chf)
    nativo = conn.execute("SELECT net_worth FROM net_worth_snapshots WHERE snapshot_date=? "
                          "AND currency_ref='CHF'", (t1,)).fetchone()[0]
    assert q.get_summary(conn, "MAX", ccy="CHF")["nav"] == pytest.approx(float(nativo), abs=1e-9)
    controlli, ok = _esito(conn)
    assert next(c for c in controlli if c["nome"] == "nav_per_fixing")["ok"]


# --- allocazione -----------------------

def _posizioni_a_base_chf(conn, *, gonfia: float = 1.0) -> None:
    """Posizioni dell'ultima data riscritte a base CHF come le scrive IBKR dopo il cambio
    di base: base = valore nativo x cambio IBKR (qui il BCE del giorno x 1,001, cioe' uno
    scarto IBKR-BCE dello 0,1%). `gonfia` manomette la base (controprova)."""
    as_of = conn.execute("SELECT MAX(as_of_date) FROM positions").fetchone()[0]
    for pid, cur_nat, mv in conn.execute(
            "SELECT id, currency, market_value FROM positions WHERE as_of_date=?", (as_of,)
    ).fetchall():
        def R(v):
            if v == "EUR":
                return 1.0
            return float(conn.execute(
                "SELECT rate_to_eur FROM fx_rates WHERE currency=? AND date<=? "
                "ORDER BY date DESC LIMIT 1", (v, as_of)).fetchone()[0])
        base = float(mv) / R(cur_nat) * R("CHF") * 1.001 * gonfia
        conn.execute("UPDATE positions SET market_value_base=?, base_currency='CHF' "
                     "WHERE id=?", (round(base, 4), pid))
    conn.commit()


def test_allocazione_a_basi_miste_esatta_in_ogni_vista_e_vicina_fra_viste(conn):
    _posizioni_a_base_chf(conn)
    controlli, ok = _esito(conn)
    per_nome = {c["nome"]: c for c in controlli}
    assert per_nome["allocazione_ricalcolo"]["ok"], per_nome["allocazione_ricalcolo"]
    assert per_nome["allocazione_somma_100"]["ok"]
    assert per_nome["allocazione_fra_viste"]["ok"]
    assert "punti" in per_nome["allocazione_fra_viste"]["dettaglio"]


def test_controprova_base_manomessa_supera_la_tolleranza_fra_viste(conn):
    """Una posizione a base CHF gonfiata del 10%: dentro ogni vista l'API resta uguale
    al ricalcolo (stessa regola, stesso dato), ma fra le viste le quote si spostano
    oltre 0,25 punti → FAIL del solo controllo fra viste."""
    _posizioni_a_base_chf(conn)
    pid = conn.execute("SELECT id FROM positions WHERE as_of_date=(SELECT MAX(as_of_date) "
                       "FROM positions) AND currency <> 'CHF' ORDER BY id LIMIT 1").fetchone()[0]
    conn.execute("UPDATE positions SET market_value_base = market_value_base * 1.10 WHERE id=?",
                 (pid,))
    conn.commit()
    controlli, ok = _esito(conn)
    falliti = {c["nome"] for c in controlli if not c["ok"]}
    assert falliti == {"allocazione_fra_viste"}


def test_controprova_api_diversa_dal_ricalcolo_fallisce(conn, monkeypatch):
    vera = q.get_allocation

    def storta(c, ccy="EUR"):
        out = vera(c, ccy=ccy)
        if out["holdings"]:
            out["holdings"][0]["value"] += 0.01
        return out

    monkeypatch.setattr(q, "get_allocation", storta)
    controlli, ok = _esito(conn)
    assert not next(c for c in controlli if c["nome"] == "allocazione_ricalcolo")["ok"]
