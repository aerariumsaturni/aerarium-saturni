"""
Calcolo dell'indice TWR (Time-Weighted Return) giornaliero.

Convenzione flussi (start-of-day, allineata a IBKR PortfolioAnalyst):
    Il flusso netto di un giorno (flow > 0 = deposito, flow < 0 = prelievo) si
    considera disponibile per l'investimento DALL'INIZIO della giornata. Il
    rendimento giornaliero è quindi calcolato sulla base FINANZIATA del giorno:

        r_t = NAV_t / (NAV_{t-1} + flow_t) - 1

    In questo modo i flussi esterni non distorcono il rendimento e il guadagno
    del giorno è ripartito sull'intero capitale a rischio: un deposito di 50 €
    disponibile a inizio giornata che porta il NAV da 100 a 160 produce
    r = 160/(100+50)-1 = 0.0667, non il fuorviante 60%.

    Perché start-of-day e non end-of-day (vecchia convenzione (NAV-flow)/NAV_prec):
    le due coincidono a <0.1pp quando i flussi sono piccoli rispetto al NAV, ma
    divergono quando un grosso deposito cade su una base minuscola (per esempio
    €5.000 su €1.000). La validazione contro PortfolioAnalyst (TWR ufficiale IBKR)
    riproduce ESATTAMENTE i numeri solo con la convenzione start-of-day.

    L'indice parte da 1.0 al primo punto e riflette la crescita "pura" del portafoglio.

Interfaccia pubblica:
    twr_index(navs, flows) -> list[tuple[date, float]]
    twr_return(index, start, end) -> float
    drop_leading_zero_navs(navs) -> list[tuple[date, float]]
    align_flows(navs, tx) -> dict[date, float]

Comportamento ai bordi di twr_return:
    Se start > end, viene sollevato ValueError.
    Se start o end sono fuori dall'intervallo coperto dall'indice, viene sollevato
    ValueError. Vengono usati i punti con data <= start (più recente) e <= end
    (più recente): in questo modo è possibile interrogare date esatte o date
    all'interno di un weekend senza che la funzione esploda.
    Eccezione: se start è prima del primo punto dell'indice, ValueError perché non
    esiste un punto di ribasso valido.
    L'indice passato a twr_return non deve necessariamente essere ordinato: la
    funzione ne ordina internamente una copia per data.
"""

from __future__ import annotations

import bisect
from datetime import date
from typing import Sequence


def twr_index(
    navs: Sequence[tuple[date, float]],
    flows: dict[date, float],
) -> list[tuple[date, float]]:
    """Calcola l'indice TWR giornaliero (serie di crescita di 1 €).

    Argomenti:
        navs:  lista (data, NAV_fine_giorno) — può arrivare non ordinata.
        flows: dict {data: flusso_netto} — assenza di chiave = flusso zero.

    Ritorna:
        Lista (data, indice) della stessa lunghezza di navs, ordinata per data.
        Il primo punto ha sempre indice 1.0.
        Se navs è vuota, ritorna lista vuota.
    """
    if not navs:
        return []

    # Ordina per data
    sorted_navs = sorted(navs, key=lambda x: x[0])

    result: list[tuple[date, float]] = []
    current_index = 1.0

    for i, (day, nav) in enumerate(sorted_navs):
        if i == 0:
            # Primo punto: indice = 1.0 per definizione
            result.append((day, current_index))
        else:
            prev_nav = sorted_navs[i - 1][1]
            flow = flows.get(day, 0.0)
            # Convenzione start-of-day: la base del giorno è il NAV
            # precedente PIÙ il flusso esterno (disponibile da inizio giornata).
            base = prev_nav + flow
            # Protezione: base = 0 renderebbe il rendimento indefinito (divisione per zero)
            if base == 0.0:
                raise ValueError(
                    f"La base del giorno {day} (NAV precedente + flusso) è 0.0: "
                    "impossibile calcolare il rendimento giornaliero (divisione per zero)."
                )
            # Rendimento giornaliero neutralizzato dai flussi esterni
            r_t = nav / base - 1.0
            current_index = current_index * (1.0 + r_t)
            result.append((day, current_index))

    return result


def twr_return(
    index: list[tuple[date, float]],
    start: date,
    end: date,
) -> float:
    """Calcola il rendimento TWR tra start e end usando l'indice pre-calcolato.

    Il rendimento è: index[end] / index[start] - 1.

    Usa il punto con data <= start più recente come base, e il punto con data
    <= end più recente come valore finale. Solleva ValueError nei seguenti casi:
      - start > end (intervallo invertito).
      - start è prima del primo punto dell'indice.
      - end è dopo l'ultimo punto dell'indice.

    L'indice in input non deve essere necessariamente ordinato: la funzione
    ordina internamente una copia per data prima di lavorarci.

    Argomenti:
        index: output di twr_index (accetta qualsiasi ordine).
        start: data di inizio dell'intervallo (inclusa).
        end:   data di fine dell'intervallo (inclusa).
    """
    if not index:
        raise ValueError("Indice vuoto: impossibile calcolare il rendimento.")

    # Lavora su una copia ordinata per data, così l'ordine dell'input non influisce
    sorted_index = sorted(index, key=lambda p: p[0])

    first_date = sorted_index[0][0]
    last_date = sorted_index[-1][0]

    # Controllo ordine logico dell'intervallo
    if start > end:
        raise ValueError(
            f"start={start} è successivo a end={end}: l'intervallo deve essere start <= end."
        )
    if start < first_date:
        raise ValueError(
            f"start={start} è prima del primo punto dell'indice ({first_date})."
        )
    if end > last_date:
        raise ValueError(
            f"end={end} è dopo l'ultimo punto dell'indice ({last_date})."
        )

    # Cerca il punto più recente con data <= start
    start_value = None
    for day, val in sorted_index:
        if day <= start:
            start_value = val
        else:
            break

    # Cerca il punto più recente con data <= end
    end_value = None
    for day, val in sorted_index:
        if day <= end:
            end_value = val

    # I controlli precedenti garantiscono che start_value e end_value siano trovati
    if start_value is None or end_value is None:
        raise ValueError("Impossibile trovare i punti di indice per l'intervallo richiesto.")

    return end_value / start_value - 1.0


# --- Helper di pulizia degli input TWR (condivisi da API e cancello storico) ---
# Vivono qui, nel layer analitico (fonte unica delle metriche), così sia
# api/queries.py sia analytics/check_gate_storico.py applicano la STESSA pulizia
# prima di chiamare twr_index.


def drop_leading_zero_navs(
    navs: Sequence[tuple[date, float]],
) -> list[tuple[date, float]]:
    """Scarta il prefisso di snapshot a NAV 0 (conto aperto ma non finanziato).

    Prima del primo finanziamento il rendimento non è definito e un NAV precedente
    pari a 0 farebbe esplodere twr_index. La serie deve partire dal primo giorno
    con patrimonio non nullo. Precondizione: `navs` ordinata per data crescente.
    """
    result = list(navs)
    while result and result[0][1] == 0.0:
        result.pop(0)
    return result


def align_flows(
    navs: Sequence[tuple[date, float]],
    tx: Sequence[tuple[date, float]],
) -> dict[date, float]:
    """Aggancia ogni flusso al primo snapshot NAV con data >= alla sua data.

    twr_index cerca i flussi per data ESATTA sugli snapshot NAV: un versamento in
    un giorno senza snapshot (weekend/festivo, o un settlement che il NAV recepisce
    il giorno dopo) verrebbe ignorato e quindi contato come rendimento, gonfiando il
    TWR. Allineandolo al primo giorno-NAV che lo recepisce, il TWR lo neutralizza
    correttamente. I flussi successivi all'ultimo snapshot sono ignorati (non ancora
    riflessi nel NAV). Precondizione: `navs` ordinata per data crescente.
    """
    nav_dates = [d for d, _ in navs]
    flows: dict[date, float] = {}
    for tx_date, amt in tx:
        i = bisect.bisect_left(nav_dates, tx_date)
        if i < len(nav_dates):
            key = nav_dates[i]
            flows[key] = flows.get(key, 0.0) + amt
    return flows
