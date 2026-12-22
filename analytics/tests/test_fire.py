"""Test di analytics/fire.py (FIRE progress e data FI).

Casi noti calcolati a mano (parametri fissati):
- fire_number: spese 20.000 × 25 = 500.000.
- months_to_fi: W0=100k, r=0, contributo 1k/mese, F=500k
  -> (500-100)/1 = 400 mesi esatti.
- caso composto: cross-check contro la forma chiusa dell'annuity
  W(t) = W0*(1+m)^t + C*((1+m)^t - 1)/m (formula diversa dall'iterazione
  implementata: se coincidono, la ricorrenza e' giusta).

Tutte le funzioni sono PURE: nessun DB, nessuna data implicita (l'ancora
temporale si passa esplicitamente), quindi i test sono deterministici.
"""

from __future__ import annotations

import math
from datetime import date

import pytest

from analytics.fire import (
    MESI_CAP_DEFAULT,
    SCENARI_DEFAULT,
    fi_scenarios,
    fire_number,
    fire_progress,
    month_after,
    monthly_rate,
    months_to_fi,
)


# ---------------------------------------------------------------------------
# fire_number
# ---------------------------------------------------------------------------

class TestFireNumber:
    def test_caso_noto_multiplo_default(self):
        """Spese 20k, multiplo default 25 (SWR 4%) -> 500k."""
        assert fire_number(20_000.0) == pytest.approx(500_000.0)

    def test_caso_noto_multiplo_esplicito(self):
        assert fire_number(20_000.0, 25.0) == pytest.approx(500_000.0)

    def test_multiplo_diverso(self):
        assert fire_number(24_000.0, 30.0) == pytest.approx(720_000.0)

    def test_spese_non_positive_sollevano(self):
        with pytest.raises(ValueError):
            fire_number(0.0)
        with pytest.raises(ValueError):
            fire_number(-100.0)

    def test_multiplo_non_positivo_solleva(self):
        with pytest.raises(ValueError):
            fire_number(20_000.0, 0.0)
        with pytest.raises(ValueError):
            fire_number(20_000.0, -25.0)


# ---------------------------------------------------------------------------
# fire_progress
# ---------------------------------------------------------------------------

class TestFireProgress:
    def test_caso_noto(self):
        assert fire_progress(125_000.0, 500_000.0) == pytest.approx(0.25)

    def test_zero_patrimonio(self):
        assert fire_progress(0.0, 500_000.0) == pytest.approx(0.0)

    def test_oltre_il_traguardo_supera_uno(self):
        """Il progresso NON si tronca a 1: oltre il numero FIRE e' > 100%."""
        assert fire_progress(600_000.0, 500_000.0) == pytest.approx(1.2)

    def test_fire_number_non_positivo_solleva(self):
        with pytest.raises(ValueError):
            fire_progress(100_000.0, 0.0)


# ---------------------------------------------------------------------------
# monthly_rate (composizione mensile del rendimento annuo)
# ---------------------------------------------------------------------------

class TestMonthlyRate:
    def test_zero(self):
        assert monthly_rate(0.0) == pytest.approx(0.0)

    def test_compone_al_rendimento_annuo(self):
        """12 mesi al tasso mensile ricompongono ESATTAMENTE il tasso annuo."""
        m = monthly_rate(0.05)
        assert (1.0 + m) ** 12 == pytest.approx(1.05)

    def test_monotono_nei_tre_scenari(self):
        assert monthly_rate(0.08) > monthly_rate(0.05) > monthly_rate(0.02) > 0.0

    def test_rendimento_impossibile_solleva(self):
        """r <= -100% annuo non e' un rendimento definibile."""
        with pytest.raises(ValueError):
            monthly_rate(-1.0)


# ---------------------------------------------------------------------------
# months_to_fi (ricorrenza deterministica W(t+1) = W(t)(1+m) + C)
# ---------------------------------------------------------------------------

class TestMonthsToFi:
    def test_caso_noto_rendimento_zero(self):
        """W0=100k, r=0, C=1k, F=500k -> (500-100)/1 = 400 mesi."""
        assert months_to_fi(100_000.0, 500_000.0, 0.0, 1_000.0) == 400

    def test_gia_raggiunto_zero_mesi(self):
        assert months_to_fi(500_000.0, 500_000.0, 0.05, 0.0) == 0
        assert months_to_fi(600_000.0, 500_000.0, 0.0, 0.0) == 0

    def test_irraggiungibile_oltre_il_cap(self):
        """Cap onesto a 60 anni: oltre -> None, non una data fantasiosa."""
        assert months_to_fi(1_000.0, 1e9, 0.02, 100.0) is None

    def test_zero_patrimonio_zero_contributo(self):
        """Da 0 senza contributi non si arriva da nessuna parte."""
        assert months_to_fi(0.0, 500_000.0, 0.05, 0.0) is None

    def test_cross_check_forma_chiusa_senza_capitale(self):
        """W0=0: la ricorrenza deve coincidere con l'annuity in forma chiusa.

        W(t) = C*((1+m)^t - 1)/m  ->  t_min = ceil(ln(1 + F*m/C) / ln(1+m)).
        """
        capitale, target, r, c = 0.0, 100_000.0, 0.05, 1_000.0
        m = monthly_rate(r)
        atteso = math.ceil(math.log(1.0 + target * m / c) / math.log(1.0 + m))
        assert months_to_fi(capitale, target, r, c) == atteso

    def test_cross_check_forma_chiusa_con_capitale(self):
        """W0>0: W(t) = W0*(1+m)^t + C*((1+m)^t - 1)/m >= F."""
        capitale, target, r, c = 50_000.0, 300_000.0, 0.08, 500.0
        m = monthly_rate(r)
        # t_min dalla forma chiusa: (1+m)^t >= (F + C/m) / (W0 + C/m)
        atteso = math.ceil(
            math.log((target + c / m) / (capitale + c / m)) / math.log(1.0 + m)
        )
        assert months_to_fi(capitale, target, r, c) == atteso

    def test_monotonia_nel_rendimento(self):
        """A parita' di resto, un rendimento maggiore non allunga MAI i tempi."""
        base = months_to_fi(100_000.0, 500_000.0, 0.02, 1_000.0)
        piu_alto = months_to_fi(100_000.0, 500_000.0, 0.08, 1_000.0)
        assert base is not None and piu_alto is not None
        assert piu_alto <= base

    def test_validazioni(self):
        with pytest.raises(ValueError):
            months_to_fi(100.0, 0.0, 0.05, 100.0)  # fire_number <= 0
        with pytest.raises(ValueError):
            months_to_fi(100.0, 500.0, 0.05, -1.0)  # contributo negativo
        with pytest.raises(ValueError):
            months_to_fi(-1.0, 500.0, 0.05, 100.0)  # patrimonio negativo


# ---------------------------------------------------------------------------
# month_after ("AAAA-MM" a k mesi dall'ancora)
# ---------------------------------------------------------------------------

class TestMonthAfter:
    def test_zero_mesi_mese_corrente(self):
        assert month_after(date(2026, 7, 11), 0) == "2026-07"

    def test_caso_noto_400_mesi(self):
        """2026-07 + 400 mesi = 33 anni e 4 mesi -> 2059-11."""
        assert month_after(date(2026, 7, 11), 400) == "2059-11"

    def test_scavalca_l_anno(self):
        assert month_after(date(2026, 12, 15), 1) == "2027-01"

    def test_giorno_del_mese_irrilevante(self):
        assert month_after(date(2026, 1, 31), 13) == "2027-02"


# ---------------------------------------------------------------------------
# fi_scenarios (i 3 scenari deterministici del contratto API)
# ---------------------------------------------------------------------------

class TestFiScenarios:
    def test_default_prudente_base_ottimista(self):
        out = fi_scenarios(100_000.0, 500_000.0, 1_000.0, oggi=date(2026, 7, 1))
        assert [s["nome"] for s in out] == ["prudente", "base", "ottimista"]
        assert [s["rendimento_annuo"] for s in out] == [0.02, 0.05, 0.08]

    def test_struttura_scenario(self):
        out = fi_scenarios(100_000.0, 500_000.0, 1_000.0, oggi=date(2026, 7, 1))
        for s in out:
            assert set(s.keys()) == {"nome", "rendimento_annuo", "data_fi", "anni"}

    def test_coerenza_con_months_to_fi(self):
        """data_fi e anni derivano ESATTAMENTE da months_to_fi (stessa verita')."""
        oggi = date(2026, 7, 1)
        out = fi_scenarios(100_000.0, 500_000.0, 1_000.0, oggi=oggi)
        for s in out:
            mesi = months_to_fi(100_000.0, 500_000.0, s["rendimento_annuo"], 1_000.0)
            assert mesi is not None
            assert s["data_fi"] == month_after(oggi, mesi)
            assert s["anni"] == pytest.approx(round(mesi / 12.0, 1))

    def test_ottimista_arriva_prima_del_prudente(self):
        out = fi_scenarios(100_000.0, 500_000.0, 1_000.0, oggi=date(2026, 7, 1))
        anni = [s["anni"] for s in out]
        assert anni[2] <= anni[1] <= anni[0]

    def test_irraggiungibile_data_e_anni_null(self):
        out = fi_scenarios(0.0, 500_000.0, 0.0, oggi=date(2026, 7, 1))
        for s in out:
            assert s["data_fi"] is None
            assert s["anni"] is None

    def test_scenario_custom_rendimento_zero(self):
        """Scenario r=0 iniettato: caso noto 400 mesi -> 2059-11, 33.3 anni."""
        out = fi_scenarios(
            100_000.0, 500_000.0, 1_000.0,
            oggi=date(2026, 7, 1),
            scenari=({"nome": "piatto", "rendimento_annuo": 0.0},),
        )
        assert out == [{
            "nome": "piatto",
            "rendimento_annuo": 0.0,
            "data_fi": "2059-11",
            "anni": 33.3,
        }]


# ---------------------------------------------------------------------------
# Costanti del contratto
# ---------------------------------------------------------------------------

def test_cap_default_60_anni():
    assert MESI_CAP_DEFAULT == 60 * 12


def test_scenari_default_immutabili_e_completi():
    assert isinstance(SCENARI_DEFAULT, tuple)
    assert [s["nome"] for s in SCENARI_DEFAULT] == ["prudente", "base", "ottimista"]
