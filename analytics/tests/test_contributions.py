"""Test per analytics/contributions.py — versato netto cumulato e mediana
dei totali mensili dei depositi (default contributo FIRE/Monte Carlo)."""

from datetime import date
from decimal import Decimal

import pytest

from analytics.contributions import cumulative_contributions, median_monthly_deposits


def d(y: int, m: int, day: int) -> date:
    """Shorthand per costruire date nei test."""
    return date(y, m, day)


class TestCumulativeContributions:
    """Test per la funzione cumulative_contributions."""

    def test_caso_vuoto_ritorna_lista_vuota(self):
        """Lista di flussi vuota → lista vuota."""
        assert cumulative_contributions([]) == []

    def test_toycase_spec(self):
        """Toy-case esatto dalla spec: 3 flussi con un prelievo."""
        flows = [
            (d(2026, 1, 5), Decimal("800")),
            (d(2026, 3, 1), Decimal("-200")),
            (d(2026, 4, 1), Decimal("100")),
        ]
        result = cumulative_contributions(flows)
        assert result == [
            (d(2026, 1, 5), Decimal("800")),
            (d(2026, 3, 1), Decimal("600")),
            (d(2026, 4, 1), Decimal("700")),
        ]

    def test_input_non_ordinato_viene_ordinato(self):
        """L'input può arrivare non ordinato; il risultato deve essere ordinato."""
        flows = [
            (d(2026, 4, 1), Decimal("100")),
            (d(2026, 1, 5), Decimal("800")),
            (d(2026, 3, 1), Decimal("-200")),
        ]
        result = cumulative_contributions(flows)
        assert result[0][0] == d(2026, 1, 5)
        assert result[-1][0] == d(2026, 4, 1)
        assert result[-1][1] == Decimal("700")

    def test_due_flussi_stessa_data_si_sommano(self):
        """Due flussi nello stesso giorno devono produrre un unico punto."""
        flows = [
            (d(2026, 1, 1), Decimal("500")),
            (d(2026, 1, 1), Decimal("300")),   # stessa data
            (d(2026, 2, 1), Decimal("200")),
        ]
        result = cumulative_contributions(flows)
        # I due flussi di gennaio si sommano a 800; poi cumulato = 1000
        assert len(result) == 2
        assert result[0] == (d(2026, 1, 1), Decimal("800"))
        assert result[1] == (d(2026, 2, 1), Decimal("1000"))

    def test_singolo_flusso(self):
        """Un solo flusso: la serie ha un punto, pari al flusso stesso."""
        flows = [(d(2026, 6, 1), Decimal("1000"))]
        result = cumulative_contributions(flows)
        assert result == [(d(2026, 6, 1), Decimal("1000"))]

    def test_solo_prelievi_da_saldo_preesistente(self):
        """Versamento iniziale seguito da prelievo: il cumulato può diventare negativo."""
        flows = [
            (d(2026, 1, 1), Decimal("200")),
            (d(2026, 6, 1), Decimal("-300")),
        ]
        result = cumulative_contributions(flows)
        assert result[-1][1] == Decimal("-100")

    def test_tipi_restituiti_sono_decimal(self):
        """Gli importi nel risultato devono essere Decimal, non float."""
        flows = [(d(2026, 1, 1), Decimal("100"))]
        result = cumulative_contributions(flows)
        assert isinstance(result[0][1], Decimal)


class TestMedianMonthlyDeposits:
    """Mediana dei totali mensili dei depositi, su mesi solari consecutivi.

    Finestra: dal mese del primo deposito all'ultimo mese solare CONCLUSO
    (il mese di `today` è escluso perché parziale); i mesi senza depositi
    contano come 0.
    """

    TODAY = d(2026, 7, 12)  # il mese corrente (2026-07) è parziale: escluso

    def test_storia_vuota_ritorna_none(self):
        """Nessun deposito → None (nessun default stimabile)."""
        assert median_monthly_deposits([], self.TODAY) is None

    def test_solo_depositi_nel_mese_corrente_ritorna_none(self):
        """Depositi solo nel mese parziale corrente → None."""
        deposits = [(d(2026, 7, 5), Decimal("300"))]
        assert median_monthly_deposits(deposits, self.TODAY) is None

    def test_singolo_mese_concluso(self):
        """Un solo mese concluso: la mediana è il totale di quel mese."""
        deposits = [(d(2026, 6, 5), Decimal("200")), (d(2026, 6, 9), Decimal("100"))]
        r = median_monthly_deposits(deposits, self.TODAY)
        assert r is not None
        assert r.median == pytest.approx(300.0)
        assert r.months == 1
        assert r.first_month == "2026-06"
        assert r.last_month == "2026-06"

    def test_mesi_a_zero_inclusi_nella_finestra(self):
        """I mesi solari senza depositi contano come 0 (anche in coda)."""
        # Depositi solo a gen e mar; finestra gen..giu = 6 mesi (feb, apr,
        # mag, giu a zero) → mediana su [300, 0, 300, 0, 0, 0] = 0.
        deposits = [(d(2026, 1, 5), Decimal("300")), (d(2026, 3, 5), Decimal("300"))]
        r = median_monthly_deposits(deposits, self.TODAY)
        assert r is not None
        assert r.months == 6
        assert r.median == pytest.approx(0.0)

    def test_outlier_assorbito_dalla_mediana(self):
        """Storia realistica: la mediana ignora il mese outlier e gli extra.

        Storia inventata: un primo versamento, qualche mese a zero, un
        outlier enorme, poi un ritmo regolare con due extra → mediana
        attesa = il ritmo regolare.
        """
        deposits = [
            (d(2025, 5, 12), Decimal("500")),
            (d(2025, 8, 18), Decimal("20000")),
            (d(2025, 9, 5), Decimal("2000")),
            (d(2025, 10, 5), Decimal("200")),
            (d(2025, 11, 5), Decimal("200")),
            (d(2025, 12, 5), Decimal("200")),
            (d(2026, 1, 7), Decimal("900")),
            (d(2026, 2, 5), Decimal("200")),
            (d(2026, 3, 5), Decimal("200")),
            (d(2026, 4, 5), Decimal("200")),
            (d(2026, 5, 5), Decimal("200")),
            (d(2026, 6, 5), Decimal("450.1234")),
            (d(2026, 7, 6), Decimal("200")),  # mese corrente parziale: escluso
        ]
        r = median_monthly_deposits(deposits, self.TODAY)
        assert r is not None
        assert r.months == 14  # mag-2025..giu-2026, inclusi giu-lug 2025 a zero
        assert r.first_month == "2025-05"
        assert r.last_month == "2026-06"
        assert r.median == pytest.approx(200.0)

    def test_piu_depositi_stesso_mese_si_sommano(self):
        """Due tranche nello stesso mese fanno un unico totale mensile."""
        deposits = [
            (d(2026, 4, 5), Decimal("200")),
            (d(2026, 4, 9), Decimal("100")),
            (d(2026, 5, 5), Decimal("300")),
            (d(2026, 6, 5), Decimal("300")),
        ]
        r = median_monthly_deposits(deposits, self.TODAY)
        assert r is not None
        assert r.months == 3
        assert r.median == pytest.approx(300.0)

    def test_numero_pari_di_mesi_media_dei_centrali(self):
        """Mediana su un numero pari di mesi = media dei due centrali."""
        deposits = [
            (d(2026, 3, 5), Decimal("100")),
            (d(2026, 4, 5), Decimal("200")),
            (d(2026, 5, 5), Decimal("400")),
            (d(2026, 6, 5), Decimal("800")),
        ]
        r = median_monthly_deposits(deposits, self.TODAY)
        assert r is not None
        assert r.median == pytest.approx(300.0)  # (200+400)/2

    def test_cavallo_di_anno(self):
        """La finestra attraversa il cambio anno senza saltare mesi."""
        deposits = [(d(2025, 11, 5), Decimal("300")), (d(2026, 2, 5), Decimal("300"))]
        r = median_monthly_deposits(deposits, d(2026, 3, 1))
        assert r is not None
        assert r.months == 4  # nov, dic, gen, feb
        assert r.first_month == "2025-11"
        assert r.last_month == "2026-02"

    def test_ritorna_float(self):
        """Il risultato è float anche con input Decimal (contratto API)."""
        deposits = [(d(2026, 6, 5), Decimal("300"))]
        r = median_monthly_deposits(deposits, self.TODAY)
        assert r is not None
        assert isinstance(r.median, float)

    def test_input_non_ordinato(self):
        """L'ordine dell'input non conta."""
        deposits = [
            (d(2026, 6, 5), Decimal("500")),
            (d(2026, 4, 5), Decimal("100")),
            (d(2026, 5, 5), Decimal("300")),
        ]
        r = median_monthly_deposits(deposits, self.TODAY)
        assert r is not None
        assert r.median == pytest.approx(300.0)
