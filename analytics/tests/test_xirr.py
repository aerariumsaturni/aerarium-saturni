"""Test per analytics/xirr.py — XIRR (tasso interno money-weighted, actual/365)."""

import math
from datetime import date

import pytest

from analytics.xirr import xirr


def d(y: int, m: int, day: int) -> date:
    """Shorthand per costruire date nei test."""
    return date(y, m, day)


def npv(rate: float, cashflows: list[tuple[date, float]]) -> float:
    """NPV helper: Σ cf_i / (1+r)^(t_i/365), con t_i = (data_i - data_min).days.
    Usato nei test di auto-consistenza per verificare che xirr azzeri davvero il NPV.
    """
    base = min(cf[0] for cf in cashflows)
    return sum(
        cf / (1.0 + rate) ** ((day - base).days / 365.0)
        for day, cf in cashflows
    )


class TestXirr:
    """Test per la funzione xirr."""

    def test_toycase_a_rendimento_10_percento(self):
        """
        Toy-case (a): investimento di 1000 € → 1100 € dopo esattamente 1 anno.
        Dal punto di vista dell'investitore: deposito = -1000, valore finale = +1100.
        XIRR atteso: ~0.10 (entro 1e-4).
        """
        flows = [
            (d(2025, 1, 1), -1000.0),
            (d(2026, 1, 1), +1100.0),
        ]
        result = xirr(flows)
        assert abs(result - 0.10) < 1e-4

    def test_toycase_b_rendimento_zero(self):
        """
        Toy-case (b): restituita la stessa somma versata.
        XIRR atteso: ~0.0 (entro 1e-4).
        """
        flows = [
            (d(2025, 1, 1), -1000.0),
            (d(2026, 1, 1), +1000.0),
        ]
        result = xirr(flows)
        assert abs(result - 0.0) < 1e-4

    def test_toycase_c_autoconsistenza_multiflow(self):
        """
        Test di auto-consistenza (c): serie con più flussi.
        Piano d'accumulo mensile: 5 versamenti da -200 € poi exit +1200 €.
        Non calcoliamo il tasso a mano: verifichiamo che NPV(xirr_result) < 1e-6.
        """
        flows = [
            (d(2025, 1, 1),  -200.0),
            (d(2025, 4, 1),  -200.0),
            (d(2025, 7, 1),  -200.0),
            (d(2025, 10, 1), -200.0),
            (d(2026, 1, 1),  -200.0),
            (d(2026, 6, 1), +1200.0),
        ]
        result = xirr(flows)
        residuo = abs(npv(result, flows))
        assert residuo < 1e-6, (
            f"NPV non azzerato: NPV({result:.6f}) = {residuo:.2e}"
        )

    def test_autoconsistenza_rendimento_negativo(self):
        """
        Auto-consistenza con rendimento negativo (perdita).
        Versato 1000 €, recuperato solo 800 € dopo 1 anno.
        """
        flows = [
            (d(2025, 1, 1), -1000.0),
            (d(2026, 1, 1),  +800.0),
        ]
        result = xirr(flows)
        # XIRR deve essere negativo
        assert result < 0.0
        # E deve azzerare il NPV
        assert abs(npv(result, flows)) < 1e-6

    def test_autoconsistenza_flussi_irregolari(self):
        """
        Auto-consistenza con flussi a intervalli irregolari.
        Simula un portafoglio reale con PAC irregolare.
        """
        flows = [
            (d(2025, 1, 5),  -800.0),
            (d(2025, 3, 15), -500.0),
            (d(2025, 7, 1),  -300.0),
            (d(2026, 6, 1), +1900.0),
        ]
        result = xirr(flows)
        assert abs(npv(result, flows)) < 1e-6

    def test_nessun_flusso_positivo_solleva_valueerror(self):
        """Solo flussi negativi (tutti uscite): ValueError perché non c'è rientro."""
        flows = [
            (d(2025, 1, 1), -1000.0),
            (d(2026, 1, 1),  -500.0),
        ]
        with pytest.raises(ValueError):
            xirr(flows)

    def test_nessun_flusso_negativo_solleva_valueerror(self):
        """Solo flussi positivi (tutti entrate): ValueError perché non c'è investimento."""
        flows = [
            (d(2025, 1, 1), +1000.0),
            (d(2026, 1, 1),  +500.0),
        ]
        with pytest.raises(ValueError):
            xirr(flows)

    def test_flusso_singolo_solleva_valueerror(self):
        """Un solo flusso non permette di definire un rendimento."""
        with pytest.raises(ValueError):
            xirr([(d(2025, 1, 1), -1000.0)])

    def test_rendimento_alto_converge(self):
        """Rendimento molto alto (~100%): verifica convergenza e auto-consistenza."""
        flows = [
            (d(2025, 1, 1), -1000.0),
            (d(2026, 1, 1), +2000.0),
        ]
        result = xirr(flows)
        assert abs(result - 1.0) < 1e-4
        assert abs(npv(result, flows)) < 1e-6
