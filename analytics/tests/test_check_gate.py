"""Test della logica di confronto del cancello delle metriche (parte pura, senza DB)."""

from analytics.check_gate import (
    GATE_RANGE,
    TOL_PNL_REL,
    TOL_TWR_PP,
    _format,
    asof_warning,
    evaluate_gate,
)


def test_asof_warning_se_date_disallineate():
    # BLINDATURA: nostri dati al 06-19 vs RoR IBKR al 06-22.
    w = asof_warning("2026-06-19", "2026-06-22")
    assert w != ""
    assert "2026-06-19" in w and "2026-06-22" in w
    assert "disallinea" in w.lower() or "non valido" in w.lower()


def test_asof_nessun_warning_se_coincidono():
    assert asof_warning("2026-06-19", "2026-06-19") == ""


def test_asof_nessun_warning_se_non_fornita():
    assert asof_warning("2026-06-19", None) == ""


def test_gate_range_e_sempre_ytd():
    # BLINDATURA: il cancello deve confrontare SEMPRE su YTD, mai su MAX/lifetime.
    # Se qualcuno cambiasse il periodo del cancello, questo test fallisce.
    assert GATE_RANGE == "YTD"


def test_output_mostra_periodo_e_avvisa_no_max():
    # BLINDATURA: l'output deve dichiarare il periodo (YTD) con le date e avvisare
    # di NON usare numeri lifetime/MAX -> impossibile confrontare YTD vs MAX per sbaglio.
    r = evaluate_gate(our_twr_pp=8.40, our_pnl=2010.0, ibkr_twr_pp=8.0, ibkr_pnl=2000.0)
    out = _format(r, "2026-01-01", "2026-06-19")
    assert "YTD" in out
    assert "2026-01-01" in out and "2026-06-19" in out
    assert "lifetime" in out.lower() or "MAX" in out


def test_gate_pass_entro_tolleranza():
    # nostro TWR 8.40%, IBKR 8.00% -> |Δ|=0.40 pp <= 0.5 pp; guadagno entro 1%
    r = evaluate_gate(our_twr_pp=8.40, our_pnl=2010.0, ibkr_twr_pp=8.00, ibkr_pnl=2000.0)
    assert r["twr_ok"] is True
    assert r["pnl_ok"] is True
    assert r["overall"] is True


def test_gate_fail_twr_fuori_tolleranza():
    # |Δ TWR| = 1.40 pp > 0.5 pp -> FAIL anche se il guadagno combacia
    r = evaluate_gate(our_twr_pp=8.40, our_pnl=2010.0, ibkr_twr_pp=7.00, ibkr_pnl=2010.0)
    assert r["twr_ok"] is False
    assert r["overall"] is False


def test_gate_fail_guadagno_fuori_tolleranza():
    # guadagno nostro 2010 vs IBKR 1700 -> Δrel ~18% > 1% -> FAIL
    r = evaluate_gate(our_twr_pp=8.40, our_pnl=2010.0, ibkr_twr_pp=8.40, ibkr_pnl=1700.0)
    assert r["pnl_ok"] is False
    assert r["overall"] is False


def test_gate_bordo_tolleranza_twr():
    # esattamente al bordo: |Δ| == 0.5 pp deve essere PASS (<=)
    r = evaluate_gate(our_twr_pp=14.00, our_pnl=4000.0, ibkr_twr_pp=14.0 - TOL_TWR_PP, ibkr_pnl=4000.0)
    assert r["twr_ok"] is True


def test_gate_bordo_tolleranza_pnl():
    # guadagno esattamente all'1% relativo deve essere PASS (<=)
    ibkr = 4000.0
    nostro = ibkr * (1 + TOL_PNL_REL)
    r = evaluate_gate(our_twr_pp=13.0, our_pnl=nostro, ibkr_twr_pp=13.0, ibkr_pnl=ibkr)
    assert r["pnl_ok"] is True
