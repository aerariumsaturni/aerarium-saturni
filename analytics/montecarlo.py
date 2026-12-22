"""Simulazioni Monte Carlo del patrimonio.

Funzioni PURE su NumPy: nessun DB, nessuna rete, nessuna data implicita.
I CALCOLI vivono QUI (Python/NumPy), mai in un LLM (vincolo ferreo del task).

Metodo (ASSUNZIONI dichiarate, ripetute nel contratto API):
- **Bootstrap i.i.d. dei rendimenti GIORNALIERI** dell'indice TWR reale
  (una sola verità sui rendimenti). NIENTE ipotesi di normalità:
  si ricampiona la distribuzione empirica così com'è.
- **Drift DICHIARATO via ri-centraggio in log-spazio:** su uno
  storico corto la media del campione NON è una stima del rendimento atteso
  (Merton 1980) — se viene passato `rendimento_atteso` (media GEOMETRICA
  annua target), i fattori giornalieri vengono ri-centrati con
  `recenter_daily_growth` PRIMA del campionamento: la posizione delle
  traiettorie è il target dichiarato, la dispersione resta quella empirica.
  Default `None` = comportamento storico (drift implicito del campione).
- **Limite dichiarato:** uno storico di pochi anni è corto: il
  campione sottostima le code (crolli/rally mai visti nel periodo) e il
  bootstrap i.i.d. ignora l'autocorrelazione (volatility clustering).
- **Passo di simulazione MENSILE:** un rendimento mensile simulato =
  prodotto di 21 rendimenti giornalieri ricampionati (21 ≈ giorni di
  borsa in un mese).
- **Contributo mensile a FINE mese:** W(t+1) = W(t) × fattore_mese + C
  (il contributo del mese non matura il rendimento del suo stesso mese;
  stessa convenzione della proiezione deterministica FIRE).
- **Seed FISSO** (SEED_DEFAULT): risultati riproducibili tra i reload
  della dashboard. È una scelta di STABILITÀ UI, non di rigore statistico:
  un seed diverso darebbe percentili leggermente diversi.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Sequence

import numpy as np

# Seed fisso: stessa simulazione a ogni reload della dashboard (stabilità UI,
# non rigore statistico — vedi docstring del modulo). Il valore non ha
# altro significato.
SEED_DEFAULT = 20260711

# Giorni di borsa per mese simulato: 21 (≈ 252 giorni di borsa / 12 mesi).
GIORNI_PER_MESE = 21

# Giorni di borsa per anno: 252 = 12 mesi × GIORNI_PER_MESE — la convenzione
# di annualizzazione del ri-centraggio (coerente col passo mensile).
GIORNI_PER_ANNO = 12 * GIORNI_PER_MESE

# Default fissati dalla scelta fissata: 10.000 traiettorie, 240 mesi (20 anni).
TRAIETTORIE_DEFAULT = 10_000
MESI_DEFAULT = 240

# Orizzonti di sintesi (anni) per la tabella e la probabilità FIRE.
ANNI_ORIZZONTI_DEFAULT: tuple[int, ...] = (5, 10, 20)


def daily_returns_from_index(
    index: Sequence[tuple[date, float]],
) -> list[float]:
    """Estrae i rendimenti giornalieri dall'indice TWR: r_i = idx_i/idx_{i-1} - 1.

    L'input è l'output di analytics.twr.twr_index (accetta qualsiasi ordine:
    viene ordinato per data internamente, come fa twr_return).

    Args:
        index: serie (data, valore_indice) — almeno 2 punti, valori > 0.

    Returns:
        Lista dei rendimenti giornalieri, in ordine cronologico.

    Raises:
        ValueError: con meno di 2 punti (nessun rendimento definibile) o con
        un valore dell'indice <= 0 (non è un indice TWR valido).
    """
    if len(index) < 2:
        raise ValueError(
            "Servono almeno 2 punti dell'indice TWR per estrarre i rendimenti "
            f"giornalieri (ricevuti: {len(index)})."
        )
    ordinato = sorted(index, key=lambda p: p[0])
    values = [v for _, v in ordinato]
    if any(v <= 0.0 for v in values):
        raise ValueError(
            "L'indice TWR contiene valori <= 0: rendimenti non definibili."
        )
    return [values[i] / values[i - 1] - 1.0 for i in range(1, len(values))]


def recenter_daily_growth(
    rendimenti_giornalieri: Sequence[float],
    target_annuo: float,
    giorni_per_anno: int = GIORNI_PER_ANNO,
) -> list[float]:
    """Ri-centra i fattori di crescita giornalieri sul drift dichiarato.

    Shift moltiplicativo in log-spazio («de-mean & re-drift»): con n rendimenti
    nel campione, `G_sample = (Π (1+r_i))^(giorni_per_anno/n)` (media geometrica
    annualizzata del campione) e `G_target = 1 + target_annuo`, ogni fattore
    diventa `g'_i = k · (1+r_i)` con `k = (G_target / G_sample)^(1/giorni_per_anno)`.

    GARANZIA MATEMATICA (esatta per costruzione, a meno del rounding float —
    i log-rendimenti sono time-additive, quindi moltiplicare ogni fattore per
    k trasla ogni log-rendimento della stessa costante):
    - la media GEOMETRICA annualizzata dei fattori ri-centrati è ESATTAMENTE
      `G_target`;
    - la FORMA della distribuzione in log-spazio è preservata (traslazione
      pura): varianza, skewness, curtosi e code empiriche restano identiche;
    - tutti i fattori restano > 0 (k > 0, 1+r_i > 0): nessun patrimonio
      negativo spurio.

    Args:
        rendimenti_giornalieri: storico dei rendimenti giornalieri (non vuoto,
                                ogni r_i > -1).
        target_annuo:           media geometrica annua target (> -1); in questo
                                progetto è un rendimento REALE.
        giorni_per_anno:        convenzione di annualizzazione (> 0, default 252).

    Returns:
        Lista dei fattori di crescita giornalieri ri-centrati (g'_i > 0),
        nello stesso ordine del campione.

    Raises:
        ValueError: su input fuori dominio (messaggi espliciti).
    """
    if len(rendimenti_giornalieri) == 0:
        raise ValueError(
            "Storico rendimenti_giornalieri vuoto: nulla da ri-centrare."
        )
    if target_annuo <= -1.0:
        raise ValueError(
            f"target_annuo deve essere > -1 (ricevuto: {target_annuo})"
        )
    if giorni_per_anno <= 0:
        raise ValueError(
            f"giorni_per_anno deve essere > 0 (ricevuto: {giorni_per_anno})"
        )
    growth = 1.0 + np.asarray(rendimenti_giornalieri, dtype=np.float64)
    if np.any(growth <= 0.0):
        raise ValueError(
            "Il campione contiene fattori di crescita <= 0 (rendimento <= -100%): "
            "ri-centraggio in log-spazio non definito."
        )
    # In log-spazio: ln(k) = ln(G_target)/giorni_per_anno - media dei log-fattori
    # (numericamente stabile: niente prodotti lunghi di float).
    log_k = np.log1p(target_annuo) / giorni_per_anno - np.log(growth).mean()
    k = float(np.exp(log_k))
    return [float(g) for g in k * growth]


def simulate_paths(
    w0: float,
    rendimenti_giornalieri: Sequence[float],
    contributo_mensile: float,
    mesi: int = MESI_DEFAULT,
    traiettorie: int = TRAIETTORIE_DEFAULT,
    seed: int = SEED_DEFAULT,
    giorni_per_mese: int = GIORNI_PER_MESE,
    rendimento_atteso: float | None = None,
) -> np.ndarray:
    """Simula le traiettorie del patrimonio col bootstrap dei rendimenti.

    Per ogni mese e ogni traiettoria si estraggono `giorni_per_mese` rendimenti
    giornalieri (con reimmissione, i.i.d.) dallo storico; il fattore del mese è
    il loro prodotto composto. Poi: W(t+1) = W(t) × fattore + contributo.

    Args:
        w0:                     patrimonio iniziale (>= 0).
        rendimenti_giornalieri: storico dei rendimenti giornalieri (non vuoto).
        contributo_mensile:     versamento a fine mese (>= 0).
        mesi:                   orizzonte in mesi (> 0).
        traiettorie:            numero di traiettorie (> 0).
        seed:                   seed del generatore (fisso di default).
        giorni_per_mese:        rendimenti giornalieri composti per mese (> 0).
        rendimento_atteso:      drift DICHIARATO (media geometrica annua target,
): i fattori vengono ri-centrati con
                                recenter_daily_growth prima del campionamento;
                                None (default) = nessun ri-centraggio
                                (comportamento storico, retro-compatibile).

    Returns:
        Array (mesi+1, traiettorie): la riga m è il patrimonio a fine mese m
        su tutte le traiettorie; la riga 0 vale w0.

    Raises:
        ValueError: su input fuori dominio (messaggi espliciti).
    """
    if w0 < 0.0:
        raise ValueError(f"w0 deve essere >= 0 (ricevuto: {w0})")
    if contributo_mensile < 0.0:
        raise ValueError(
            f"contributo_mensile deve essere >= 0 (ricevuto: {contributo_mensile})"
        )
    if mesi <= 0:
        raise ValueError(f"mesi deve essere > 0 (ricevuto: {mesi})")
    if traiettorie <= 0:
        raise ValueError(f"traiettorie deve essere > 0 (ricevuto: {traiettorie})")
    if giorni_per_mese <= 0:
        raise ValueError(
            f"giorni_per_mese deve essere > 0 (ricevuto: {giorni_per_mese})"
        )
    if len(rendimenti_giornalieri) == 0:
        raise ValueError(
            "Storico rendimenti_giornalieri vuoto: nulla da ricampionare."
        )

    rng = np.random.default_rng(seed)
    # Fattori di crescita giornalieri (1 + r): il bootstrap campiona questi.
    # Con drift dichiarato i fattori sono ri-centrati in log-spazio
    # sul target; l'annualizzazione segue il passo (12 mesi × giorni_per_mese).
    if rendimento_atteso is None:
        growth = 1.0 + np.asarray(rendimenti_giornalieri, dtype=np.float64)
    else:
        growth = np.asarray(
            recenter_daily_growth(
                rendimenti_giornalieri,
                rendimento_atteso,
                giorni_per_anno=12 * giorni_per_mese,
            ),
            dtype=np.float64,
        )

    paths = np.empty((mesi + 1, traiettorie), dtype=np.float64)
    paths[0] = w0
    w = np.full(traiettorie, w0, dtype=np.float64)
    # Loop sui mesi (la ricorrenza col contributo è sequenziale per natura);
    # dentro il mese tutto è vettoriale: (traiettorie × giorni) campioni.
    for m in range(1, mesi + 1):
        idx = rng.integers(0, growth.size, size=(traiettorie, giorni_per_mese))
        fattore_mese = growth[idx].prod(axis=1)
        w = w * fattore_mese + contributo_mensile
        paths[m] = w
    return paths


def run_montecarlo(
    w0: float,
    rendimenti_giornalieri: Sequence[float],
    contributo_mensile: float,
    fire_number: float | None = None,
    mesi: int = MESI_DEFAULT,
    traiettorie: int = TRAIETTORIE_DEFAULT,
    seed: int = SEED_DEFAULT,
    giorni_per_mese: int = GIORNI_PER_MESE,
    anni_orizzonti: Sequence[int] = ANNI_ORIZZONTI_DEFAULT,
    rendimento_atteso: float | None = None,
) -> dict[str, Any]:
    """Simula e sintetizza: percentili annuali, orizzonti, probabilità FIRE.

    I punti restituiti sono ANNUALI (fine anno 1..mesi//12): 20 punti per
    curva sull'orizzonte default — leggerezza del payload; la simulazione
    sottostante resta mensile.

    Args:
        (come simulate_paths, incluso `rendimento_atteso` — drift dichiarato,
        None = comportamento storico — più:)
        fire_number:    capitale obiettivo per prob_fire; None = niente
                        probabilità FIRE (prob_fire = []).
        anni_orizzonti: anni delle righe di sintesi (solo quelli <= mesi/12).

    Returns:
        dict con chiavi:
          percentili: {"p10"|"p50"|"p90": [{"anno": n, "valore": w}, ...]};
          orizzonti:  [{"anni": n, "p10": w, "p50": w, "p90": w}, ...];
          prob_fire:  [{"anni": n, "probabilita": q}, ...] — quota di
                      traiettorie con W(n anni) >= fire_number.
    """
    paths = simulate_paths(
        w0, rendimenti_giornalieri, contributo_mensile,
        mesi=mesi, traiettorie=traiettorie, seed=seed,
        giorni_per_mese=giorni_per_mese, rendimento_atteso=rendimento_atteso,
    )

    anni = list(range(1, mesi // 12 + 1))
    annual = paths[[a * 12 for a in anni]]  # (n_anni, traiettorie)
    p10, p50, p90 = np.percentile(annual, [10.0, 50.0, 90.0], axis=1)

    def _serie(vals: np.ndarray) -> list[dict[str, Any]]:
        return [
            {"anno": a, "valore": float(v)} for a, v in zip(anni, vals)
        ]

    percentili = {"p10": _serie(p10), "p50": _serie(p50), "p90": _serie(p90)}

    idx_anno = {a: i for i, a in enumerate(anni)}
    orizzonti: list[dict[str, Any]] = []
    prob_fire: list[dict[str, Any]] = []
    for a in anni_orizzonti:
        if a not in idx_anno:
            continue  # orizzonte oltre i mesi simulati: non inventato
        i = idx_anno[a]
        orizzonti.append({
            "anni": a,
            "p10": float(p10[i]),
            "p50": float(p50[i]),
            "p90": float(p90[i]),
        })
        if fire_number is not None:
            prob_fire.append({
                "anni": a,
                "probabilita": float((annual[i] >= fire_number).mean()),
            })

    return {
        "percentili": percentili,
        "orizzonti": orizzonti,
        "prob_fire": prob_fire,
    }
