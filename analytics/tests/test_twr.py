"""Test per analytics/twr.py — indice TWR e rendimento time-weighted."""

from datetime import date, timedelta

import pytest

from analytics.twr import twr_index, twr_return


def d(y: int, m: int, day: int) -> date:
    """Shorthand per costruire date nei test."""
    return date(y, m, day)


# Date di base per i toy-case
D0 = d(2026, 1, 1)
D1 = d(2026, 1, 2)
D2 = d(2026, 1, 3)


class TestTwrIndex:
    """Test per twr_index: calcolo dell'indice giornaliero."""

    def test_primo_punto_e_sempre_1(self):
        """Il primo punto dell'indice deve valere esattamente 1.0."""
        navs = [(D0, 100.0), (D1, 110.0)]
        index = twr_index(navs, {})
        assert index[0][1] == 1.0

    def test_nessun_flusso_crescita_pura(self):
        """Senza flussi esterni, l'indice riflette la crescita pura del NAV."""
        navs = [(D0, 100.0), (D1, 110.0)]
        # r1 = 110/100 - 1 = 0.10 → index[1] = 1.0 * 1.10 = 1.10
        index = twr_index(navs, {})
        assert len(index) == 2
        assert abs(index[1][1] - 1.10) < 1e-9

    def test_deposito_a_meta_neutralizza_il_flusso(self):
        """
        Toy-case (b) dalla spec: deposito a metà — convenzione start-of-day.
        navs: D0=100, D1=160, D2=176 — flows: D1=+50
        r1 = 160/(100+50) - 1 = 0.0666667   (base = NAV_prec + flusso)
        r2 = 176/(160+0)  - 1 = 0.10
        index: [1.0, 1.0666667, 1.1733333]
        """
        navs = [(D0, 100.0), (D1, 160.0), (D2, 176.0)]
        flows = {D1: 50.0}
        index = twr_index(navs, flows)
        assert abs(index[0][1] - 1.0) < 1e-9
        assert abs(index[1][1] - (160.0 / 150.0)) < 1e-9
        assert abs(index[2][1] - (160.0 / 150.0) * 1.10) < 1e-9

    def test_prelievo_neutralizza_il_flusso(self):
        """
        Toy-case (c) con prelievo — convenzione start-of-day.
        navs: D0=100, D1=90, D2=99 — flows: D1=-20
        r1 = 90/(100-20) - 1 = 90/80 - 1 = 0.125   (base = NAV_prec + flusso)
        r2 = 99/(90+0)   - 1 = 0.10
        index: [1.0, 1.125, 1.2375]
        """
        navs = [(D0, 100.0), (D1, 90.0), (D2, 99.0)]
        flows = {D1: -20.0}
        index = twr_index(navs, flows)
        assert abs(index[0][1] - 1.0) < 1e-9
        assert abs(index[1][1] - 1.125) < 1e-9
        assert abs(index[2][1] - 1.2375) < 1e-9

    def test_input_non_ordinato_viene_ordinato(self):
        """twr_index deve tollerare navs in ordine sparso."""
        navs = [(D1, 110.0), (D0, 100.0)]
        index = twr_index(navs, {})
        assert index[0][0] == D0
        assert index[1][0] == D1

    def test_singolo_nav_ritorna_solo_primo_punto(self):
        """Con un solo NAV, l'indice contiene un solo punto: 1.0."""
        navs = [(D0, 100.0)]
        index = twr_index(navs, {})
        assert len(index) == 1
        assert index[0][1] == 1.0

    def test_flusso_assente_trattato_come_zero(self):
        """Una data senza flusso nel dict deve comportarsi come flow=0."""
        navs = [(D0, 100.0), (D1, 110.0), (D2, 121.0)]
        # Nessun flusso: ogni giorno +10%
        index = twr_index(navs, {})
        assert abs(index[2][1] - 1.21) < 1e-9


class TestTwrReturn:
    """Test per twr_return: rendimento su un intervallo."""

    def _build_index(self, navs, flows=None):
        """Helper: costruisce l'indice e lo restituisce."""
        return twr_index(navs, flows or {})

    def test_toycase_a_nessun_flusso(self):
        """Toy-case (a): senza flussi, TWR = 10% su 2 giorni."""
        navs = [(D0, 100.0), (D1, 110.0)]
        index = self._build_index(navs)
        result = twr_return(index, D0, D1)
        assert abs(result - 0.10) < 1e-9

    def test_toycase_b_deposito_a_meta(self):
        """Toy-case (b): deposito a metà — TWR = 17.33% start-of-day (non 76%)."""
        navs = [(D0, 100.0), (D1, 160.0), (D2, 176.0)]
        index = self._build_index(navs, {D1: 50.0})
        result = twr_return(index, D0, D2)
        # (160/150) * (176/160) - 1 = 1.1733333 - 1
        assert abs(result - ((160.0 / 150.0) * 1.10 - 1.0)) < 1e-9

    def test_toycase_c_prelievo(self):
        """Toy-case (c): prelievo — TWR = 23.75% start-of-day (il prelievo non distorce)."""
        navs = [(D0, 100.0), (D1, 90.0), (D2, 99.0)]
        index = self._build_index(navs, {D1: -20.0})
        result = twr_return(index, D0, D2)
        # (90/80) * (99/90) - 1 = 1.2375 - 1
        assert abs(result - 0.2375) < 1e-9

    def test_intervallo_parziale(self):
        """twr_return su un sotto-intervallo deve usare solo quei punti."""
        navs = [(D0, 100.0), (D1, 110.0), (D2, 121.0)]
        index = self._build_index(navs)
        # Solo D1→D2: indice[D1]=1.10, indice[D2]=1.21 → ritorno = 1.21/1.10 - 1 = 0.10
        result = twr_return(index, D1, D2)
        assert abs(result - 0.10) < 1e-9

    def test_start_uguale_end_ritorna_zero(self):
        """Se start == end, il rendimento è 0."""
        navs = [(D0, 100.0), (D1, 110.0)]
        index = self._build_index(navs)
        result = twr_return(index, D0, D0)
        assert abs(result - 0.0) < 1e-9

    def test_start_fuori_range_solleva_valueerror(self):
        """Se start è prima del primo punto dell'indice, solleva ValueError."""
        navs = [(D1, 100.0), (D2, 110.0)]
        index = self._build_index(navs)
        with pytest.raises(ValueError):
            twr_return(index, D0, D2)

    def test_end_fuori_range_solleva_valueerror(self):
        """Se end è dopo l'ultimo punto dell'indice, solleva ValueError."""
        navs = [(D0, 100.0), (D1, 110.0)]
        index = self._build_index(navs)
        future = D2
        with pytest.raises(ValueError):
            twr_return(index, D0, future)

    def test_start_maggiore_end_solleva_valueerror(self):
        """Se start > end, twr_return deve sollevare ValueError."""
        navs = [(D0, 100.0), (D1, 110.0), (D2, 121.0)]
        index = self._build_index(navs)
        with pytest.raises(ValueError, match="start"):
            twr_return(index, D2, D0)

    def test_twr_return_ordine_indice_non_influisce(self):
        """twr_return deve dare lo stesso risultato indipendentemente dall'ordine dell'indice."""
        navs = [(D0, 100.0), (D1, 110.0), (D2, 121.0)]
        index_ordinato = twr_index(navs, {})
        # Invertiamo l'ordine dell'indice in input a twr_return
        index_invertito = list(reversed(index_ordinato))
        r_ordinato = twr_return(index_ordinato, D0, D2)
        r_invertito = twr_return(index_invertito, D0, D2)
        assert abs(r_ordinato - r_invertito) < 1e-9


class TestTwrIndexGuards:
    """Test per i controlli di dominio in twr_index."""

    def test_nav_precedente_zero_solleva_valueerror(self):
        """Se il NAV del giorno precedente è 0, twr_index solleva ValueError con la data."""
        d0 = date(2026, 1, 1)
        d1 = date(2026, 1, 2)
        with pytest.raises(ValueError, match=str(d1)):
            twr_index([(d0, 0.0), (d1, 100.0)], {})
