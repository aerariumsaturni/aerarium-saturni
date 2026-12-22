"""FIRE progress e data di indipendenza finanziaria.

Funzioni PURE: nessun DB, nessuna rete, nessuna data implicita (l'ancora
temporale si passa sempre come argomento). Consumano gli aggregati di saving rate
(burn rate, investito mensile) e il patrimonio corrente calcolati altrove.

Convenzioni :
- Tutto in termini REALI (potere d'acquisto di oggi): le spese si assumono
  costanti nel tempo e i rendimenti degli scenari sono rendimenti REALI
  (gia' al netto dell'inflazione). Nessuna indicizzazione da applicare.
- Proiezione mensile deterministica: W(t+1) = W(t) * (1 + r_mensile) + C,
  con r_mensile ricavato dal rendimento annuo per composizione:
  r_mensile = (1 + r_annuo)^(1/12) - 1.
- Data FI = primo mese t con W(t) >= numero FIRE. Cap onesto a 60 anni:
  oltre il cap la data e' None («non raggiungibile con queste ipotesi»),
  non una data fantasiosa.
- SOLO scenari deterministici: le traiettorie probabilistiche (Monte Carlo)
  arrivano con Monte Carlo (piccoli passi), qui niente NumPy.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Sequence

# Cap della proiezione: 60 anni (720 mesi). Oltre, la FI si dichiara non
# raggiungibile con le ipotesi correnti invece di stampare date irrealistiche.
MESI_CAP_DEFAULT = 60 * 12

# Scenari deterministici del contratto API (rendimento REALE annuo).
SCENARI_DEFAULT: tuple[dict[str, Any], ...] = (
    {"nome": "prudente", "rendimento_annuo": 0.02},
    {"nome": "base", "rendimento_annuo": 0.05},
    {"nome": "ottimista", "rendimento_annuo": 0.08},
)


def fire_number(spese_annue: float, multiplo: float = 25.0) -> float:
    """Numero FIRE = spese annue × multiplo.

    Il default 25× equivale a un safe withdrawal rate del 4% annuo
    (regola del 4%: prelevando il 4% del capitale si coprono le spese).

    Args:
        spese_annue: spese annue in EUR reali (> 0).
        multiplo:    multiplo delle spese (> 0), default 25.

    Returns:
        Il capitale obiettivo in EUR.

    Raises:
        ValueError: se spese_annue o multiplo non sono positivi.
    """
    if spese_annue <= 0.0:
        raise ValueError(f"spese_annue deve essere > 0 (ricevuto: {spese_annue})")
    if multiplo <= 0.0:
        raise ValueError(f"multiplo deve essere > 0 (ricevuto: {multiplo})")
    return spese_annue * multiplo


def fire_progress(patrimonio: float, fire_num: float) -> float:
    """Frazione di completamento: patrimonio / numero FIRE.

    NON viene troncata a 1.0: oltre il traguardo il progresso supera il 100%
    (informazione vera, la presentazione decide come mostrarla).

    Raises:
        ValueError: se fire_num non e' positivo.
    """
    if fire_num <= 0.0:
        raise ValueError(f"fire_num deve essere > 0 (ricevuto: {fire_num})")
    return patrimonio / fire_num


def monthly_rate(rendimento_annuo: float) -> float:
    """Tasso mensile equivalente per composizione: (1+r)^(1/12) - 1.

    Dodici mesi al tasso mensile ricompongono esattamente il tasso annuo.

    Raises:
        ValueError: se rendimento_annuo <= -1 (perdita totale o oltre:
        il tasso composto non e' definito).
    """
    if rendimento_annuo <= -1.0:
        raise ValueError(
            f"rendimento_annuo deve essere > -1 (ricevuto: {rendimento_annuo})"
        )
    return (1.0 + rendimento_annuo) ** (1.0 / 12.0) - 1.0


def months_to_fi(
    patrimonio: float,
    fire_num: float,
    rendimento_annuo: float,
    contributo_mensile: float,
    max_mesi: int = MESI_CAP_DEFAULT,
) -> int | None:
    """Mesi alla FI con la ricorrenza deterministica W(t+1) = W(t)(1+m) + C.

    Args:
        patrimonio:         capitale di partenza W(0) in EUR reali (>= 0).
        fire_num:           capitale obiettivo (> 0).
        rendimento_annuo:   rendimento REALE annuo (composto mensile).
        contributo_mensile: versamento a fine mese in EUR reali (>= 0).
        max_mesi:           cap onesto della proiezione (default 720 = 60 anni).

    Returns:
        Il primo mese t (0 = gia' raggiunto) con W(t) >= fire_num,
        oppure None se non si raggiunge entro max_mesi.

    Raises:
        ValueError: su input fuori dominio (vedi controlli).
    """
    if fire_num <= 0.0:
        raise ValueError(f"fire_num deve essere > 0 (ricevuto: {fire_num})")
    if patrimonio < 0.0:
        raise ValueError(f"patrimonio deve essere >= 0 (ricevuto: {patrimonio})")
    if contributo_mensile < 0.0:
        raise ValueError(
            f"contributo_mensile deve essere >= 0 (ricevuto: {contributo_mensile})"
        )
    m = monthly_rate(rendimento_annuo)  # valida anche rendimento_annuo

    w = patrimonio
    if w >= fire_num:
        return 0
    for t in range(1, max_mesi + 1):
        w = w * (1.0 + m) + contributo_mensile
        if w >= fire_num:
            return t
    return None  # oltre il cap: non raggiungibile con queste ipotesi


def month_after(oggi: date, mesi: int) -> str:
    """Mese 'AAAA-MM' a `mesi` mesi di distanza dall'ancora `oggi`.

    Il giorno del mese dell'ancora e' irrilevante: si ragiona per mesi interi
    (la proiezione e' mensile, una precisione al giorno sarebbe finta).
    """
    tot = oggi.year * 12 + (oggi.month - 1) + mesi
    return f"{tot // 12:04d}-{tot % 12 + 1:02d}"


def fi_scenarios(
    patrimonio: float,
    fire_num: float,
    contributo_mensile: float,
    oggi: date,
    scenari: Sequence[dict[str, Any]] = SCENARI_DEFAULT,
    max_mesi: int = MESI_CAP_DEFAULT,
) -> list[dict[str, Any]]:
    """Data FI per ciascuno scenario deterministico.

    Args:
        patrimonio:         capitale di partenza (EUR reali).
        fire_num:           capitale obiettivo (> 0).
        contributo_mensile: versamento mensile (EUR reali, >= 0).
        oggi:               ancora temporale della proiezione (mese 0).
        scenari:            sequenza di {nome, rendimento_annuo}.
        max_mesi:           cap della proiezione.

    Returns:
        Lista di {nome, rendimento_annuo, data_fi, anni} nell'ordine dato:
        data_fi = 'AAAA-MM' oppure None se oltre il cap; anni = mesi/12
        arrotondato a 1 decimale, oppure None.
    """
    out: list[dict[str, Any]] = []
    for sc in scenari:
        mesi = months_to_fi(
            patrimonio, fire_num, sc["rendimento_annuo"], contributo_mensile, max_mesi
        )
        out.append({
            "nome": sc["nome"],
            "rendimento_annuo": sc["rendimento_annuo"],
            "data_fi": month_after(oggi, mesi) if mesi is not None else None,
            "anni": round(mesi / 12.0, 1) if mesi is not None else None,
        })
    return out
