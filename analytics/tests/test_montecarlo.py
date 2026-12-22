"""Test del modulo Monte Carlo. TDD: scritti PRIMA del codice.

Proprieta' verificate con seed fisso e casi degeneri (verificabili a mano):
  - rendimenti tutti 0 + contributo -> crescita lineare ESATTA W(m) = W0 + C*m;
  - storia vuota / 0 traiettorie -> errore pulito (ValueError con messaggio);
  - percentili ordinati p10 <= p50 <= p90 su ogni anno;
  - contributo 0 e rendimento storico costante r -> valore atteso noto
    W(m) = W0 * (1+r)^(21*m) (tutte le traiettorie identiche);
  - contributo aggiunto a FINE mese (non matura rendimento nel suo primo mese);
  - seed fisso -> risultati riproducibili; seed diverso -> traiettorie diverse.

Ri-centraggio del drift (TDD: test scritti PRIMA del codice):
  - identita' algebrica: media geometrica annualizzata dei fattori ri-centrati
    = target (entro 1e-9);
  - forma preservata: momenti centrali dei log-rendimenti invariati;
  - retro-compatibilita': senza target (None) comportamento identico a prima;
  - stocasticita' vera e convergenza della mediana al compound deterministico.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest

from analytics.montecarlo import (
    GIORNI_PER_ANNO,
    GIORNI_PER_MESE,
    MESI_DEFAULT,
    SEED_DEFAULT,
    TRAIETTORIE_DEFAULT,
    daily_returns_from_index,
    recenter_daily_growth,
    run_montecarlo,
    simulate_paths,
)


# ---------------------------------------------------------------------------
# daily_returns_from_index — estrazione rendimenti dall'indice TWR
# ---------------------------------------------------------------------------

class TestDailyReturnsFromIndex:
    def test_rendimenti_da_indice(self):
        """r_i = idx_i / idx_{i-1} - 1, nell'ordine della serie."""
        index = [
            (date(2026, 1, 1), 1.0),
            (date(2026, 1, 2), 1.02),
            (date(2026, 1, 3), 0.969),
        ]
        rets = daily_returns_from_index(index)
        assert rets == pytest.approx([0.02, 0.969 / 1.02 - 1.0])

    def test_indice_disordinato_viene_ordinato(self):
        """L'indice puo' arrivare non ordinato (come twr_index accetta navs)."""
        index = [
            (date(2026, 1, 3), 1.1),
            (date(2026, 1, 1), 1.0),
            (date(2026, 1, 2), 1.05),
        ]
        rets = daily_returns_from_index(index)
        assert rets == pytest.approx([0.05, 1.1 / 1.05 - 1.0])

    def test_meno_di_due_punti_errore(self):
        with pytest.raises(ValueError):
            daily_returns_from_index([])
        with pytest.raises(ValueError):
            daily_returns_from_index([(date(2026, 1, 1), 1.0)])

    def test_valore_non_positivo_errore(self):
        """Un punto dell'indice <= 0 non e' un indice TWR valido."""
        with pytest.raises(ValueError):
            daily_returns_from_index([
                (date(2026, 1, 1), 1.0),
                (date(2026, 1, 2), 0.0),
            ])


# ---------------------------------------------------------------------------
# simulate_paths — casi degeneri esatti
# ---------------------------------------------------------------------------

class TestSimulatePathsDegeneri:
    def test_rendimenti_zero_crescita_lineare_esatta(self):
        """Tutti i rendimenti 0 + contributo C -> W(m) = W0 + C*m ESATTO,
        per ogni mese e ogni traiettoria (nessuna tolleranza)."""
        paths = simulate_paths(
            w0=1_000.0,
            rendimenti_giornalieri=[0.0, 0.0, 0.0],
            contributo_mensile=100.0,
            mesi=24,
            traiettorie=50,
        )
        assert paths.shape == (25, 50)
        for m in range(25):
            atteso = 1_000.0 + 100.0 * m
            assert (paths[m] == atteso).all()

    def test_rendimento_costante_contributo_zero_valore_noto(self):
        """Storia = un solo rendimento costante r: il bootstrap ricampiona sempre
        r, quindi W(m) = W0 * (1+r)^(21*m) su TUTTE le traiettorie."""
        r = 0.001
        paths = simulate_paths(
            w0=1_000.0,
            rendimenti_giornalieri=[r],
            contributo_mensile=0.0,
            mesi=12,
            traiettorie=20,
        )
        for m in (1, 6, 12):
            atteso = 1_000.0 * (1.0 + r) ** (GIORNI_PER_MESE * m)
            assert paths[m] == pytest.approx(atteso, rel=1e-12)

    def test_contributo_aggiunto_a_fine_mese(self):
        """Il contributo del mese NON matura il rendimento del suo stesso mese:
        W(1) = W0 * (1+r)^21 + C (non (W0+C) * (1+r)^21)."""
        r = 0.001
        paths = simulate_paths(
            w0=1_000.0,
            rendimenti_giornalieri=[r],
            contributo_mensile=100.0,
            mesi=1,
            traiettorie=5,
        )
        atteso = 1_000.0 * (1.0 + r) ** GIORNI_PER_MESE + 100.0
        assert paths[1] == pytest.approx(atteso, rel=1e-12)

    def test_riga_zero_e_il_patrimonio_iniziale(self):
        paths = simulate_paths(
            w0=42_000.0,
            rendimenti_giornalieri=[0.01, -0.01],
            contributo_mensile=0.0,
            mesi=3,
            traiettorie=7,
        )
        assert (paths[0] == 42_000.0).all()


# ---------------------------------------------------------------------------
# simulate_paths — validazioni (errori puliti)
# ---------------------------------------------------------------------------

class TestSimulatePathsValidazioni:
    def test_storia_vuota_errore_pulito(self):
        with pytest.raises(ValueError, match="rendimenti"):
            simulate_paths(1_000.0, [], 0.0, mesi=12, traiettorie=10)

    @pytest.mark.parametrize("traiettorie", [0, -1])
    def test_traiettorie_non_positive_errore(self, traiettorie):
        with pytest.raises(ValueError, match="traiettorie"):
            simulate_paths(1_000.0, [0.01], 0.0, mesi=12, traiettorie=traiettorie)

    @pytest.mark.parametrize("mesi", [0, -12])
    def test_mesi_non_positivi_errore(self, mesi):
        with pytest.raises(ValueError, match="mesi"):
            simulate_paths(1_000.0, [0.01], 0.0, mesi=mesi, traiettorie=10)

    def test_w0_negativo_errore(self):
        with pytest.raises(ValueError, match="w0"):
            simulate_paths(-1.0, [0.01], 0.0, mesi=12, traiettorie=10)

    def test_contributo_negativo_errore(self):
        with pytest.raises(ValueError, match="contributo"):
            simulate_paths(1_000.0, [0.01], -5.0, mesi=12, traiettorie=10)


# ---------------------------------------------------------------------------
# simulate_paths — riproducibilita' (seed)
# ---------------------------------------------------------------------------

class TestSeed:
    RETS = [0.012, -0.008, 0.003, 0.021, -0.015, 0.0, 0.007, -0.004]

    def test_stesso_seed_stessi_risultati(self):
        a = simulate_paths(10_000.0, self.RETS, 200.0, mesi=36, traiettorie=64)
        b = simulate_paths(10_000.0, self.RETS, 200.0, mesi=36, traiettorie=64)
        assert (a == b).all()

    def test_seed_diverso_risultati_diversi(self):
        a = simulate_paths(10_000.0, self.RETS, 200.0, mesi=36, traiettorie=64)
        b = simulate_paths(
            10_000.0, self.RETS, 200.0, mesi=36, traiettorie=64,
            seed=SEED_DEFAULT + 1,
        )
        assert (a != b).any()


# ---------------------------------------------------------------------------
# run_montecarlo — contratto e proprieta'
# ---------------------------------------------------------------------------

class TestRunMontecarlo:
    RETS = [0.012, -0.008, 0.003, 0.021, -0.015, 0.0, 0.007, -0.004]

    def test_contratto_chiavi_e_punti_annuali(self):
        """240 mesi -> 20 punti ANNUALI per percentile; orizzonti 5/10/20."""
        r = run_montecarlo(
            w0=50_000.0, rendimenti_giornalieri=self.RETS,
            contributo_mensile=300.0, fire_number=300_000.0,
            traiettorie=200,
        )
        assert set(r.keys()) == {"percentili", "orizzonti", "prob_fire"}
        for k in ("p10", "p50", "p90"):
            serie = r["percentili"][k]
            assert len(serie) == MESI_DEFAULT // 12 == 20
            assert [p["anno"] for p in serie] == list(range(1, 21))
            assert all(p["valore"] > 0 for p in serie)
        assert [o["anni"] for o in r["orizzonti"]] == [5, 10, 20]
        assert [p["anni"] for p in r["prob_fire"]] == [5, 10, 20]

    def test_percentili_ordinati(self):
        """p10 <= p50 <= p90 per ogni anno (proprieta' dei percentili)."""
        r = run_montecarlo(
            w0=50_000.0, rendimenti_giornalieri=self.RETS,
            contributo_mensile=300.0, traiettorie=400,
        )
        p10 = {p["anno"]: p["valore"] for p in r["percentili"]["p10"]}
        p50 = {p["anno"]: p["valore"] for p in r["percentili"]["p50"]}
        p90 = {p["anno"]: p["valore"] for p in r["percentili"]["p90"]}
        for anno in p10:
            assert p10[anno] <= p50[anno] <= p90[anno]

    def test_orizzonti_coerenti_coi_percentili(self):
        """L'orizzonte a N anni riporta gli stessi valori del punto annuale N."""
        r = run_montecarlo(
            w0=50_000.0, rendimenti_giornalieri=self.RETS,
            contributo_mensile=300.0, traiettorie=200,
        )
        per = {
            k: {p["anno"]: p["valore"] for p in r["percentili"][k]}
            for k in ("p10", "p50", "p90")
        }
        for o in r["orizzonti"]:
            assert o["p10"] == pytest.approx(per["p10"][o["anni"]])
            assert o["p50"] == pytest.approx(per["p50"][o["anni"]])
            assert o["p90"] == pytest.approx(per["p90"][o["anni"]])

    def test_rendimenti_zero_percentili_lineari(self):
        """Caso degenere end-to-end: percentili tutti uguali e lineari."""
        r = run_montecarlo(
            w0=1_000.0, rendimenti_giornalieri=[0.0],
            contributo_mensile=100.0, traiettorie=30,
        )
        for k in ("p10", "p50", "p90"):
            for p in r["percentili"][k]:
                assert p["valore"] == pytest.approx(1_000.0 + 100.0 * 12 * p["anno"])

    def test_prob_fire_limiti(self):
        """fire_number gia' raggiunto -> prob 1.0; irraggiungibile -> 0.0."""
        basso = run_montecarlo(
            w0=50_000.0, rendimenti_giornalieri=self.RETS,
            contributo_mensile=0.0, fire_number=1.0, traiettorie=100,
        )
        assert all(p["probabilita"] == 1.0 for p in basso["prob_fire"])
        alto = run_montecarlo(
            w0=100.0, rendimenti_giornalieri=[0.0],
            contributo_mensile=0.0, fire_number=1e12, traiettorie=100,
        )
        assert all(p["probabilita"] == 0.0 for p in alto["prob_fire"])

    def test_senza_fire_number_prob_vuota(self):
        r = run_montecarlo(
            w0=50_000.0, rendimenti_giornalieri=self.RETS,
            contributo_mensile=300.0, fire_number=None, traiettorie=50,
        )
        assert r["prob_fire"] == []

    def test_riproducibile_tra_chiamate(self):
        """Stesso input -> stesso output (seed fisso nel default)."""
        kwargs = dict(
            w0=50_000.0, rendimenti_giornalieri=self.RETS,
            contributo_mensile=300.0, fire_number=300_000.0, traiettorie=100,
        )
        assert run_montecarlo(**kwargs) == run_montecarlo(**kwargs)

    def test_default_dichiarati(self):
        """I default del modulo sono quelli fissati dalla scelta fissata."""
        assert TRAIETTORIE_DEFAULT == 10_000
        assert MESI_DEFAULT == 240
        assert GIORNI_PER_MESE == 21
        assert GIORNI_PER_ANNO == 252 == 12 * GIORNI_PER_MESE
        assert isinstance(SEED_DEFAULT, int)


# ---------------------------------------------------------------------------
# recenter_daily_growth — ri-centraggio del drift in log-spazio
# ---------------------------------------------------------------------------

class TestRecenterDailyGrowth:
    RETS = [0.012, -0.008, 0.003, 0.021, -0.015, 0.0, 0.007, -0.004]

    @pytest.mark.parametrize("target", [0.05, 0.02, 0.08, 0.0, -0.10])
    def test_garanzia_media_geometrica_annualizzata_esatta(self, target):
        """Identita' algebrica: la media geometrica annualizzata dei
        fattori ri-centrati e' ESATTAMENTE 1 + target (entro 1e-9)."""
        fattori = np.asarray(recenter_daily_growth(self.RETS, target))
        g_annua = float(np.exp(np.log(fattori).mean() * GIORNI_PER_ANNO))
        assert g_annua == pytest.approx(1.0 + target, abs=1e-9)

    def test_forma_preservata_momenti_log_identici(self):
        """Traslazione pura in log-spazio: deviazione standard (e momenti
        centrali di ordine 3 e 4) dei log-rendimenti INVARIATI."""
        fattori = np.asarray(recenter_daily_growth(self.RETS, 0.05))
        log_orig = np.log1p(np.asarray(self.RETS, dtype=np.float64))
        log_rec = np.log(fattori)
        assert log_rec.std() == pytest.approx(log_orig.std(), abs=1e-12)
        for ordine in (3, 4):
            m_orig = float(np.mean((log_orig - log_orig.mean()) ** ordine))
            m_rec = float(np.mean((log_rec - log_rec.mean()) ** ordine))
            assert m_rec == pytest.approx(m_orig, abs=1e-12)

    def test_fattori_sempre_positivi(self):
        """k > 0 e 1+r_i > 0 -> nessun fattore <= 0, anche con target basso."""
        fattori = recenter_daily_growth(self.RETS, -0.5)
        assert all(f > 0.0 for f in fattori)

    def test_storia_vuota_errore_pulito(self):
        with pytest.raises(ValueError, match="rendimenti"):
            recenter_daily_growth([], 0.05)

    def test_fattore_non_positivo_errore(self):
        """Un rendimento <= -100% non ha log: errore esplicito, non NaN."""
        with pytest.raises(ValueError, match="fattor"):
            recenter_daily_growth([0.01, -1.0], 0.05)

    def test_target_fuori_dominio_errore(self):
        with pytest.raises(ValueError, match="target"):
            recenter_daily_growth(self.RETS, -1.0)


# ---------------------------------------------------------------------------
# simulate_paths / run_montecarlo — drift dichiarato
# ---------------------------------------------------------------------------

class TestDriftDichiarato:
    RETS = [0.012, -0.008, 0.003, 0.021, -0.015, 0.0, 0.007, -0.004]

    def test_retrocompatibilita_none_identico_a_prima(self):
        """(e) Senza target (default None) il comportamento resta quello
        vecchio: nessun ri-centraggio, traiettorie bit-a-bit identiche."""
        a = simulate_paths(10_000.0, self.RETS, 200.0, mesi=36, traiettorie=64)
        b = simulate_paths(
            10_000.0, self.RETS, 200.0, mesi=36, traiettorie=64,
            rendimento_atteso=None,
        )
        assert (a == b).all()

    def test_reversibilita_target_uguale_al_campione(self):
        """G_target = G_sample riproduce il comportamento
        attuale (k = 1) a meno del rounding float."""
        log_orig = np.log1p(np.asarray(self.RETS, dtype=np.float64))
        g_sample = float(np.exp(log_orig.mean() * GIORNI_PER_ANNO)) - 1.0
        a = simulate_paths(10_000.0, self.RETS, 200.0, mesi=36, traiettorie=64)
        b = simulate_paths(
            10_000.0, self.RETS, 200.0, mesi=36, traiettorie=64,
            rendimento_atteso=g_sample,
        )
        assert b == pytest.approx(a, rel=1e-9)

    def test_stocasticita_vera_a_20_anni(self):
        """(c) Vero Monte Carlo anche ri-centrato: p10 < p50 < p90 con
        spread > 0 all'orizzonte dei 20 anni."""
        r = run_montecarlo(
            w0=50_000.0, rendimenti_giornalieri=self.RETS,
            contributo_mensile=300.0, traiettorie=2_000,
            rendimento_atteso=0.05,
        )
        o20 = next(o for o in r["orizzonti"] if o["anni"] == 20)
        assert o20["p10"] < o20["p50"] < o20["p90"]
        assert o20["p90"] - o20["p10"] > 0.0

    def test_mediana_converge_al_compound_deterministico(self):
        """(d) Sanity: con target 5% e contributi, la mediana bootstrap converge
        al compound deterministico al 5% (stessa convenzione: tasso mensile
        composto, contributo a fine mese) su 5/10/20 anni.

        TOLLERANZA DICHIARATA: ±20% relativo — la mediana del bootstrap
        converge al compound GEOMETRICO (il target e' geometrico),
        con rumore di campionamento sui percentili."""
        target = 0.05
        w0, c = 50_000.0, 300.0
        r = run_montecarlo(
            w0=w0, rendimenti_giornalieri=self.RETS, contributo_mensile=c,
            traiettorie=4_000, rendimento_atteso=target,
        )
        m = (1.0 + target) ** (1.0 / 12.0) - 1.0
        for o in r["orizzonti"]:  # 5, 10, 20 anni
            n = o["anni"] * 12
            deterministico = w0 * (1.0 + m) ** n + c * ((1.0 + m) ** n - 1.0) / m
            assert o["p50"] == pytest.approx(deterministico, rel=0.20)

    def test_sanity_antiregressione_mediana_annualizzata(self):
        """Anti-regressione sul drift: con target 5% e contributo 0
        la mediana ANNUALIZZATA a 20 anni sta in ~[4%, 6%]; sopra il 12%
        il bug del drift implicito e' tornato -> FAIL."""
        w0 = 100_000.0
        r = run_montecarlo(
            w0=w0, rendimenti_giornalieri=self.RETS, contributo_mensile=0.0,
            traiettorie=4_000, rendimento_atteso=0.05,
        )
        p50_20 = next(o for o in r["orizzonti"] if o["anni"] == 20)["p50"]
        annualizzata = (p50_20 / w0) ** (1.0 / 20.0) - 1.0
        assert 0.04 <= annualizzata <= 0.06
        assert annualizzata < 0.12  # la classe di bug non deve poter tornare
