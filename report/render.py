# Stadio 3 del riepilogo mensile: rendering dell'email HTML.
#
# Regola cardine (anti-allucinazione): OGNI numero visibile
# nell'email viene renderizzato QUI a partire dal fact-pack
# (versione 1), MAI dall'output dell'LLM.
# Il testo AI finisce in UNA sezione dedicata, chiaramente etichettata.
#
# Vincoli email:
# - CSS SOLO inline (i client email ignorano <style>/<link>);
# - layout tabellare, colonna singola max 600px → leggibile su mobile;
# - identità «Terminal Mono»: palette scura e monospace, colori ripresi
#   da web/tailwind.config.ts (fonte del tema approvato).
#
# NOTA: le scelte estetiche di questo template sono una BOZZA.

from __future__ import annotations

import html as html_lib
from datetime import date

import report  # noqa: F401 — registra i cataloghi di report/locales
from api.language import category_name
from core import settings
from core.i18n import format_date, format_month, t
from core import notify as _notify  # noqa: F401 — registra le impostazioni NOTIFY_*

# Palette — copiata da web/tailwind.config.ts (tema «Terminal Mono»).
PALETTE = {
    "ink": "#070A0D",      # sfondo pagina
    "card": "#0E1216",     # card principale
    "raised": "#11151A",   # box in rilievo (note, anomalie, commento)
    "line": "#1A2128",     # bordo principale
    "line_soft": "#161C23",  # separatori interni
    "body": "#C9D1D9",     # testo corrente
    "bright": "#EAF0F6",   # testo in evidenza
    "muted": "#5F6B78",    # testo secondario
    "steel": "#7D8896",    # etichette
    "up": "#36D399",       # semantico: guadagno
    "down": "#FF6B6B",     # semantico: perdita / attenzione
}

# Stack monospace email-safe (JetBrains Mono se installato, altrimenti fallback).
MONO = "'JetBrains Mono','SFMono-Regular',Menlo,Consolas,'Liberation Mono',monospace"

_esc = html_lib.escape


def _lang(lang: str | None) -> str:
    return lang or settings.get("APP_LANGUAGE")


# ------------------------------------------------------------ number and date formatting
# Separators, the currency pattern and the date and month names come from the catalogs, so a
# new language needs no code change.


def _number(valore: float | int, decimali: int = 2, lang: str | None = None) -> str:
    """`1234.5` as `1,234.50` (en) or `1.234,50` (it). The minus sign is kept in front."""
    lang = _lang(lang)
    testo = f"{valore:,.{decimali}f}"  # e.g. '1,234.56'
    return (testo.replace(",", "\x00").replace(".", t("report.fmt.decimal", lang))
            .replace("\x00", t("report.fmt.thousands", lang)))


def _amount(valore: float | int, pattern_key: str, lang: str) -> str:
    """`valore` inside the catalog pattern; a minus sign goes before the pattern."""
    testo = _number(valore, 2, lang)
    segno, corpo = ("-", testo[1:]) if testo.startswith("-") else ("", testo)
    return segno + t(pattern_key, lang, amount=corpo)


def _na(lang: str) -> str:
    return t("report.na", lang)


def _eur(valore: float | None, lang: str | None = None) -> str:
    lang = _lang(lang)
    return _na(lang) if valore is None else _amount(valore, "report.fmt.money", lang)


def _pct(valore: float | None, lang: str | None = None) -> str:
    lang = _lang(lang)
    return _na(lang) if valore is None else _amount(valore, "report.fmt.percent", lang)


def _con_segno(valore: float | None, key: str, lang: str | None = None) -> str:
    """With an explicit '+' on positive values; the '-' comes from the number. `key` is the
    pattern of the unit: `report.fmt.money`, `report.fmt.percent` or `report.fmt.pp`."""
    lang = _lang(lang)
    if valore is None:
        return _na(lang)
    return ("+" if valore > 0 else "") + _amount(valore, key, lang)


def _colore_segno(valore: float | None) -> str:
    """Green = up, red = down; grey when the figure is missing."""
    if valore is None:
        return PALETTE["steel"]
    return PALETTE["up"] if valore >= 0 else PALETTE["down"]


def _data(iso: str | None, lang: str) -> str:
    """'2026-06-15' as a date in the language's pattern; unrecognised input stays as it is."""
    if not iso:
        return _na(lang)
    return _esc(_data_meta(iso, lang))


def _mese(yyyymm: str | None, lang: str) -> str:
    """'2026-06' as a month name and year; unrecognised input stays as it is."""
    if not yyyymm:
        return t("report.unknown_month", lang)
    try:
        return format_month(str(yyyymm), lang)
    except (ValueError, IndexError):
        return str(yyyymm)


def _nome(gruppo: str, codice: str, lang: str) -> str:
    """The text of a code of the fact-pack (`report.<gruppo>.<codice>`); a code the catalog does
    not know is shown as it is."""
    chiave = f"report.{gruppo}.{codice.replace(' ', '_')}"
    testo = t(chiave, lang)
    return codice if testo == chiave else testo


# ------------------------------------------------------------- mattoni di layout


def _tabella(righe: str) -> str:
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'border="0">{righe}</table>'
    )


def _riga_kv(etichetta: str, valore: str, colore: str | None = None) -> str:
    """Riga chiave/valore: etichetta a sinistra, valore mono a destra."""
    colore_valore = colore or PALETTE["bright"]
    return (
        "<tr>"
        f'<td style="padding:5px 0;font-family:{MONO};font-size:12px;'
        f'color:{PALETTE["steel"]};">{_esc(etichetta)}</td>'
        f'<td align="right" style="padding:5px 0;font-family:{MONO};font-size:13px;'
        f'color:{colore_valore};white-space:nowrap;">{valore}</td>'
        "</tr>"
    )


def _riga_nota(testo: str, corsivo: bool = False) -> str:
    stile_corsivo = "font-style:italic;" if corsivo else ""
    return (
        "<tr>"
        f'<td colspan="4" style="padding:6px 0;font-family:{MONO};font-size:11px;'
        f'color:{PALETTE["muted"]};{stile_corsivo}line-height:1.5;">{_esc(testo)}</td>'
        "</tr>"
    )


def _sottotitolo(testo: str) -> str:
    return (
        "<tr>"
        f'<td colspan="4" style="padding:12px 0 4px 0;font-family:{MONO};font-size:10px;'
        f'letter-spacing:2px;color:{PALETTE["muted"]};">{_esc(testo)}</td>'
        "</tr>"
    )


def _sezione(titolo: str, corpo: str) -> str:
    """Blocco di sezione: titolo maiuscolo con filetto, poi il corpo."""
    return (
        "<tr>"
        '<td style="padding:0 24px;">'
        + _tabella(
            "<tr>"
            f'<td style="padding:18px 0 8px 0;border-bottom:1px solid {PALETTE["line"]};'
            f'font-family:{MONO};font-size:11px;letter-spacing:3px;'
            f'color:{PALETTE["steel"]};">{titolo}</td>'
            "</tr>"
            "<tr>"
            '<td style="padding:10px 0 4px 0;">' + corpo + "</td>"
            "</tr>"
        )
        + "</td>"
        "</tr>"
    )


def _sezione_mancante(chiave: str, lang: str) -> str:
    """Sezione intera a null nel fact-pack → nota onesta, niente numeri."""
    return _tabella(
        _riga_nota(
            t("report.section.missing", lang, section=t(f"report.section.name.{chiave}", lang)),
            corsivo=True,
        )
    )


def _box(corpo: str, colore_bordo: str) -> str:
    return _tabella(
        "<tr>"
        f'<td style="padding:10px 12px;background:{PALETTE["raised"]};'
        f'border-left:3px solid {colore_bordo};border-radius:4px;">{corpo}</td>'
        "</tr>"
    )


# --------------------------------------------------------------- corpi di sezione


def _corpo_patrimonio(
    patrimonio: dict | None,
    liquidita: dict | None,
    provvisorie: frozenset[str] = frozenset(),
    lang: str | None = None,
) -> str:
    lang = _lang(lang)
    righe: list[str] = []

    if patrimonio is None:
        righe.append(_riga_nota(
            t("report.section.missing", lang, section=t("report.section.name.networth", lang)),
            corsivo=True,
        ))
    else:
        delta_eur = patrimonio.get("delta_eur")
        delta_pct = patrimonio.get("delta_pct")
        twr = patrimonio.get("twr_mese_pct")
        variazione = (
            _na(lang) if delta_eur is None
            else f"{_con_segno(delta_eur, 'report.fmt.money', lang)} "
                 f"({_con_segno(delta_pct, 'report.fmt.percent', lang)})"
        )
        righe += [
            _riga_kv(t("report.networth.nav_start", lang), _eur(patrimonio.get("nav_inizio_eur"), lang)),
            _riga_kv(t("report.networth.nav_end", lang), _eur(patrimonio.get("nav_fine_eur"), lang)),
            _riga_kv(t("report.networth.change", lang), variazione, _colore_segno(delta_eur)),
            _riga_kv(t("report.networth.twr", lang), _con_segno(twr, "report.fmt.percent", lang),
                     _colore_segno(twr)),
            _riga_kv(t("report.networth.deposits", lang), _eur(patrimonio.get("versamenti_eur"), lang)),
            _riga_kv(t("report.networth.dividends", lang),
                     _eur(patrimonio.get("dividendi_netti_eur"), lang)),
            _riga_kv(
                t("report.networth.total_end", lang),
                _eur(patrimonio.get("patrimonio_totale_fine_eur"), lang),
            ),
        ]

        righe.append(_sottotitolo(t("report.benchmark.title", lang)))
        benchmark = patrimonio.get("benchmark")
        if not benchmark:
            # Lista vuota o null: benchmark non ancora popolato → onestà.
            righe.append(_riga_nota(t("report.benchmark.missing", lang), corsivo=True))
        else:
            for voce in benchmark:
                rendimento = voce.get("rendimento_mese_pct")
                delta_pp = voce.get("delta_vs_portafoglio_pp")
                righe.append(_riga_kv(
                    str(voce.get("simbolo") or _na(lang)),
                    t("report.benchmark.row", lang,
                      value=_con_segno(rendimento, "report.fmt.percent", lang),
                      delta=_con_segno(delta_pp, "report.fmt.pp", lang)),
                    _colore_segno(rendimento),
                ))

    righe.append(_sottotitolo(t("report.liquidity.title", lang)))
    if liquidita is None:
        righe.append(_riga_nota(t("report.liquidity.missing", lang), corsivo=True))
    else:
        per_banca = liquidita.get("per_banca") or []
        suffisso = f" ({t('report.provisional', lang)})"
        qualcuna_provvisoria = any(b.get("banca") in provvisorie for b in per_banca)
        righe.append(_riga_kv(
            t("report.liquidity.balance_end", lang) + (suffisso if qualcuna_provvisoria else ""),
            _eur(liquidita.get("saldo_fine_eur"), lang),
        ))
        for banca in per_banca:
            righe.append(_riga_kv(
                f"· {banca.get('banca') or _na(lang)}"
                + (suffisso if banca.get("banca") in provvisorie else ""),
                _eur(banca.get("saldo_eur"), lang),
                PALETTE["body"],
            ))

    return _tabella("".join(righe))


def _cella_tab(testo: str, colore: str, align: str = "left") -> str:
    return (
        f'<td align="{align}" style="padding:4px 6px 4px 0;font-family:{MONO};'
        f'font-size:12px;color:{colore};">{_esc(testo)}</td>'
    )


def _corpo_spese(spese: dict | None, lang: str | None = None) -> str:
    lang = _lang(lang)
    if spese is None:
        return _sezione_mancante("spending", lang)

    netto = spese.get("netto_eur")
    righe = [
        _riga_kv(t("report.spending.income", lang), _eur(spese.get("entrate_eur"), lang), PALETTE["up"]),
        _riga_kv(t("report.spending.outflow", lang), _eur(spese.get("uscite_eur"), lang),
                 PALETTE["down"]),
        _riga_kv(t("report.spending.net", lang), _con_segno(netto, "report.fmt.money", lang),
                 _colore_segno(netto)),
        _riga_kv(t("report.spending.saving_rate", lang), _pct(spese.get("saving_rate_pct"), lang)),
        _riga_kv(
            t("report.spending.saving_rate_avg", lang),
            _pct(spese.get("saving_rate_medio_pct"), lang),
            PALETTE["body"],
        ),
    ]

    righe.append(_sottotitolo(t("report.spending.by_category", lang)))
    per_categoria = spese.get("per_categoria")
    if not per_categoria:
        righe.append(_riga_nota(t("report.spending.no_categories", lang), corsivo=True))
    else:
        intestazione = "".join([
            _cella_tab(t("report.spending.col_category", lang), PALETTE["muted"]),
            _cella_tab(t("report.spending.col_month", lang), PALETTE["muted"], "right"),
            _cella_tab(t("report.spending.col_average", lang), PALETTE["muted"], "right"),
            _cella_tab("Δ", PALETTE["muted"], "right"),
        ])
        righe.append(f"<tr>{intestazione}</tr>")
        for voce in per_categoria:
            delta_pct = voce.get("delta_pct")
            # Per le spese, crescere sopra la media è un segnale negativo.
            if delta_pct is None:
                colore_delta = PALETTE["steel"]
            elif delta_pct > 0:
                colore_delta = PALETTE["down"]
            elif delta_pct < 0:
                colore_delta = PALETTE["up"]
            else:
                colore_delta = PALETTE["body"]
            righe.append(
                "<tr>"
                + _cella_tab(category_name(str(voce.get("categoria") or _na(lang)), lang), PALETTE["body"])
                + _cella_tab(_eur(voce.get("eur"), lang), PALETTE["bright"], "right")
                + _cella_tab(_eur(voce.get("media_storica_eur"), lang), PALETTE["steel"], "right")
                + _cella_tab(_con_segno(delta_pct, "report.fmt.percent", lang), colore_delta, "right")
                + "</tr>"
            )

    righe.append(_sottotitolo(t("report.spending.top", lang)))
    top_spese = spese.get("top_spese")
    if not top_spese:
        righe.append(_riga_nota(t("report.spending.no_top", lang), corsivo=True))
    else:
        for voce in top_spese:
            righe.append(
                "<tr>"
                + _cella_tab(_data(voce.get("data"), lang), PALETTE["steel"])
                + _cella_tab(str(voce.get("controparte") or _na(lang)), PALETTE["body"])
                + f'<td colspan="2" align="right" style="padding:4px 0;font-family:{MONO};'
                f'font-size:12px;color:{PALETTE["bright"]};white-space:nowrap;">'
                f"{_eur(voce.get('eur'), lang)}</td>"
                + "</tr>"
            )

    return _tabella("".join(righe))


def _corpo_obiettivi(obiettivi: dict | None, lang: str | None = None) -> str:
    lang = _lang(lang)
    if obiettivi is None:
        return _sezione_mancante("goals", lang)

    delta_pp = obiettivi.get("fire_progress_delta_pp_mese")
    posizione = obiettivi.get("montecarlo_posizione")
    righe = [
        _riga_kv(t("report.goals.fire_target", lang), _eur(obiettivi.get("fire_target_eur"), lang)),
        _riga_kv(t("report.goals.fire_progress", lang), _pct(obiettivi.get("fire_progress_pct"), lang)),
        _riga_kv(t("report.goals.progress_month", lang), _con_segno(delta_pp, "report.fmt.pp", lang),
                 _colore_segno(delta_pp)),
        _riga_kv(t("report.goals.montecarlo", lang), _esc(_nome("goals.position", posizione, lang) if posizione else _na(lang)), PALETTE["body"]),
    ]
    nota = obiettivi.get("note")
    if nota:
        righe.append(_riga_nota(str(nota)))
    return _tabella("".join(righe))


def _corpo_salute(salute: dict | None, lang: str | None = None) -> str:
    lang = _lang(lang)
    if salute is None:
        return _sezione_mancante("health", lang)

    giorni = salute.get("giorni_scoperti_fine_mese")
    righe = [
        _riga_kv(t("report.health.last_snapshot", lang), _data(salute.get("ultimo_snapshot_nav"), lang)),
        _riga_kv(
            t("report.health.uncovered_days", lang),
            _na(lang) if giorni is None else str(giorni),
            PALETTE["bright"] if not giorni else PALETTE["down"],
        ),
    ]
    buchi = salute.get("buchi_serie") or []
    if buchi:
        righe.append(_sottotitolo(t("report.health.gaps_title", lang)))
        for buco in buchi:
            righe.append(_riga_nota(f"· {buco}"))
    else:
        righe.append(_riga_kv(t("report.health.gaps_label", lang), t("report.health.none", lang),
                              PALETTE["up"]))
    for nota in salute.get("note") or []:
        righe.append(_riga_nota(str(nota)))
    return _tabella("".join(righe))


def _corpo_anomalie(anomalie: list | None, lang: str | None = None) -> str:
    lang = _lang(lang)
    if not anomalie:
        return _tabella(_riga_nota(t("report.anomalies.none", lang), corsivo=True))

    blocchi: list[str] = []
    for anomalia in anomalie:
        severita = str(anomalia.get("severita") or "info").lower()
        colore = PALETTE["down"] if severita == "attenzione" else PALETTE["steel"]
        tipo = (_nome("anomalies.type", str(anomalia["tipo"]), lang) if anomalia.get("tipo")
                else t("report.anomalies.default_type", lang))
        descrizione = str(anomalia.get("descrizione") or "")
        corpo = (
            f'<span style="font-family:{MONO};font-size:10px;letter-spacing:2px;'
            f'color:{colore};">{_esc(_nome("anomalies.severity", severita, lang).upper())}</span>'
            f'<span style="font-family:{MONO};font-size:10px;color:{PALETTE["muted"]};">'
            f" · {_esc(tipo)}</span>"
            f'<div style="padding-top:4px;font-family:{MONO};font-size:12px;'
            f'color:{PALETTE["body"]};line-height:1.5;">{_esc(descrizione)}</div>'
        )
        blocchi.append(_box(corpo, colore))
        blocchi.append('<div style="height:8px;line-height:8px;">&nbsp;</div>')
    return "".join(blocchi)


def _corpo_commento(commento: str | None, lang: str | None = None) -> str:
    lang = _lang(lang)
    if commento is None:
        corpo = (
            f'<div style="font-family:{MONO};font-size:12px;font-style:italic;'
            f'color:{PALETTE["muted"]};line-height:1.5;">'
            f'{_esc(t("report.comment.missing", lang))}</div>'
        )
        return _box(corpo, PALETTE["line"])

    # Il testo LLM è input non fidato: SEMPRE escapato, mai HTML grezzo.
    testo = _esc(commento).replace("\n", "<br>")
    corpo = (
        f'<div style="font-family:{MONO};font-size:10px;letter-spacing:1px;'
        f'color:{PALETTE["muted"]};padding-bottom:6px;">'
        f'{_esc(t("report.comment.disclaimer", lang))}</div>'
        f'<div style="font-family:{MONO};font-size:12px;color:{PALETTE["body"]};'
        f'line-height:1.6;">{testo}</div>'
    )
    return _box(corpo, PALETTE["steel"])


# --------------------------------------------------------------- blocchi di pagina


def _blocco_intestazione(meta: dict, lang: str) -> str:
    mese = _mese(meta.get("mese"), lang)
    generato = meta.get("generato_il") or ""
    data_generazione = _data(str(generato).split("T")[0], lang) if generato else _na(lang)
    return (
        "<tr>"
        '<td style="padding:24px 24px 4px 24px;">'
        f'<div style="font-family:{MONO};font-size:15px;letter-spacing:4px;'
        f'color:{PALETTE["bright"]};">{_esc(str(settings.get("APP_NAME")).upper())} '
        f'<span style="color:{PALETTE["muted"]};">// {_esc(t("report.header.subtitle", lang))}</span></div>'
        f'<div style="padding-top:8px;font-family:{MONO};font-size:20px;'
        f'color:{PALETTE["bright"]};">{_esc(mese)}</div>'
        f'<div style="padding-top:4px;font-family:{MONO};font-size:11px;'
        f'color:{PALETTE["muted"]};">{_esc(t("report.header.generated", lang, date=data_generazione))}</div>'
        "</td>"
        "</tr>"
    )


def _blocco_perimetro(meta: dict, lang: str) -> str:
    """Onestà: perimetro parziale e note sempre visibili, in cima all'email."""
    note = meta.get("note_perimetro") or []
    completo = meta.get("perimetro_completo", True)
    if completo and not note:
        return ""

    titolo = t("report.perimeter.partial" if not completo else "report.perimeter.notes", lang)
    righe_note = "".join(
        f'<div style="padding-top:4px;font-family:{MONO};font-size:11px;'
        f'color:{PALETTE["body"]};line-height:1.5;">· {_esc(str(nota))}</div>'
        for nota in note
    )
    corpo = (
        f'<div style="font-family:{MONO};font-size:10px;letter-spacing:2px;'
        f'color:{PALETTE["down"]};">{titolo}</div>' + righe_note
    )
    return (
        "<tr>"
        '<td style="padding:14px 24px 0 24px;">'
        + _box(corpo, PALETTE["down"])
        + "</td>"
        "</tr>"
    )


# ------------------------------------------- guardiano: aggiornamento, incidenti, fonti manuali
# Questi blocchi, l'oggetto dell'email e il resto del corpo passano da i18n.


def _data_meta(iso: str | None, lang: str | None) -> str:
    """Data ISO (anche con orario) del fact-pack nel formato della lingua; non riconosciuta → com'e'."""
    try:
        return format_date(date.fromisoformat(str(iso)[:10]), lang)
    except ValueError:
        return str(iso or "")


def _etichetta_blocco(testo: str, colore: str) -> str:
    return (
        f'<div style="font-family:{MONO};font-size:10px;letter-spacing:2px;'
        f'text-transform:uppercase;color:{colore};">{_esc(testo)}</div>'
    )


def _riga_testo(testo: str, colore: str, dimensione: int = 11) -> str:
    return (
        f'<div style="padding-top:4px;font-family:{MONO};font-size:{dimensione}px;'
        f'color:{colore};line-height:1.5;">{_esc(testo).replace(chr(10), "<br>")}</div>'
    )


def _riga_pagina(contenuto: str) -> str:
    return f'<tr><td style="padding:14px 24px 0 24px;">{contenuto}</td></tr>'


def _blocco_aggiornato(meta: dict, lang: str | None = None) -> str:
    """Prima riga dell'email rinviata (`--updated`): dice che sostituisce la precedente."""
    if not meta.get("updated_at"):
        return ""
    testo = t("report.updated_line", lang, date=_data_meta(meta["updated_at"], lang))
    return _riga_pagina(_box(_riga_testo(testo, PALETTE["bright"], 12), PALETTE["up"]))


def _block_open_incidents(meta: dict, lang: str | None = None) -> str:
    """Incidenti aperti con i passi per risolverli; vuoto se non ce ne sono."""
    incidenti = meta.get("open_incidents") or []
    if not incidenti:
        return ""
    box = []
    for inc in incidenti:
        corpo = (
            f'<div style="font-family:{MONO};font-size:12px;color:{PALETTE["bright"]};'
            f'line-height:1.5;">{_esc(str(inc.get("title") or inc.get("key") or ""))}</div>'
        )
        if inc.get("opened_at"):
            corpo += _riga_testo(
                t("report.incidents.since", lang, date=_data_meta(inc["opened_at"], lang)),
                PALETTE["muted"], 10)
        if inc.get("detail"):
            corpo += _riga_testo(str(inc["detail"]), PALETTE["body"])
        if inc.get("fix_steps"):
            corpo += (_riga_testo(t("report.incidents.fix", lang), PALETTE["steel"])
                      + _riga_testo(str(inc["fix_steps"]), PALETTE["body"]))
        box.append(_box(corpo, PALETTE["down"]))
    separatore = '<div style="height:8px;line-height:8px;">&nbsp;</div>'
    intestazione = _etichetta_blocco(t("report.incidents.heading", lang), PALETTE["down"])
    return _riga_pagina(intestazione + separatore.replace("8px", "6px") + separatore.join(box))


def _fonti_incomplete(meta: dict) -> list[dict]:
    """Fonti manuali senza caricamento dopo fine mese, se il banner e' attivo (altrimenti nessuna)."""
    if not settings.get("NOTIFY_MONTHLY_REPORT_MANUAL_BANNER_ENABLED"):
        return []
    return [f for f in meta.get("manual_sources") or [] if not f.get("complete")]


def _block_manual_sources(meta: dict, lang: str | None = None) -> str:
    """Un banner per fonte manuale non aggiornata dopo la fine del mese; vuoto se tutto ok."""
    fonti = _fonti_incomplete(meta)
    if not fonti:
        return ""
    mese = format_month(str(meta.get("mese")), lang) if meta.get("mese") else ""
    box = []
    for fonte in fonti:
        corpo = _riga_testo(
            t("report.manual.banner", lang, source=fonte.get("name") or fonte.get("provider_id"),
              month=mese), PALETTE["bright"], 12)
        ultimo = fonte.get("last_upload")
        corpo += _riga_testo(
            t("report.manual.last_upload", lang, date=_data_meta(ultimo, lang)) if ultimo
            else t("report.manual.no_upload", lang), PALETTE["muted"], 10)
        if fonte.get("last_movement"):
            corpo += _riga_testo(
                t("report.manual.last_movement", lang,
                  date=_data_meta(fonte["last_movement"], lang)), PALETTE["muted"], 10)
        box.append(_box(corpo, PALETTE["steel"]))
    intestazione = _etichetta_blocco(t("report.manual.heading", lang), PALETTE["steel"])
    separatore = '<div style="height:8px;line-height:8px;">&nbsp;</div>'
    return _riga_pagina(intestazione + separatore.replace("8px", "6px") + separatore.join(box))


def _banche_provvisorie(meta: dict) -> frozenset[str]:
    return frozenset(b for f in _fonti_incomplete(meta) for b in f.get("banks") or [])



def _blocco_footer(meta: dict, lang: str) -> str:
    mese = _mese(meta.get("mese"), lang)
    return (
        "<tr>"
        '<td style="padding:20px 24px 24px 24px;">'
        f'<div style="border-top:1px solid {PALETTE["line_soft"]};padding-top:12px;'
        f'font-family:{MONO};font-size:10px;color:{PALETTE["muted"]};line-height:1.6;">'
        f"{_esc(t('report.footer', lang, name=settings.get('APP_NAME'), month=mese))}"
        "</div>"
        "</td>"
        "</tr>"
    )


# ------------------------------------------------------------------- entry point


def renderizza_email(fact_pack: dict, commento: str | None, lang: str | None = None) -> str:
    """Fact-pack (+ eventuale commento AI) → documento HTML completo dell'email.

    `lang` (default APP_LANGUAGE) sceglie testi, numeri e date del corpo. Le frasi che
    arrivano dentro il fact-pack (note sul perimetro, anomalie, buchi nelle serie) restano
    come le ha scritte `analytics.monthly_report`.

    `commento=None` = motore AI assente o in errore (fail-soft): l'email parte
    comunque con i numeri e la nota di cortesia nella sezione dedicata.
    """
    lang = _lang(lang)
    meta = fact_pack.get("meta") or {}

    patrimonio = fact_pack.get("patrimonio")
    liquidita = fact_pack.get("liquidita")

    if patrimonio is None and liquidita is None:
        corpo_patrimonio = _sezione_mancante("networth", lang)
    else:
        corpo_patrimonio = _corpo_patrimonio(
            patrimonio, liquidita, _banche_provvisorie(meta), lang)

    blocchi = [
        _blocco_intestazione(meta, lang),
        _blocco_aggiornato(meta, lang),
        _block_open_incidents(meta, lang),
        _block_manual_sources(meta, lang),
        _blocco_perimetro(meta, lang),
        _sezione(t("report.section.networth", lang), corpo_patrimonio),
        _sezione(t("report.section.spending", lang), _corpo_spese(fact_pack.get("spese"), lang)),
        _sezione(t("report.section.goals", lang), _corpo_obiettivi(fact_pack.get("obiettivi"), lang)),
        _sezione(t("report.section.health", lang), _corpo_salute(fact_pack.get("salute"), lang)),
        _sezione(t("report.section.anomalies", lang), _corpo_anomalie(fact_pack.get("anomalie"), lang)),
        _sezione(t("report.section.comment", lang), _corpo_commento(commento, lang)),
        _blocco_footer(meta, lang),
    ]

    return (
        "<!DOCTYPE html>\n"
        f'<html lang="{_esc(lang)}">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_esc(t('report.page_title', lang, name=settings.get('APP_NAME'), month=_mese(meta.get('mese'), lang)))}</title>\n"
        "</head>\n"
        f'<body style="margin:0;padding:0;background:{PALETTE["ink"]};">\n'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'border="0" style="background:{PALETTE["ink"]};">\n'
        '<tr><td align="center" style="padding:24px 12px;">\n'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'border="0" style="max-width:600px;background:{PALETTE["card"]};'
        f'border:1px solid {PALETTE["line"]};border-radius:11px;">\n'
        + "\n".join(blocchi)
        + "\n</table>\n"
        "</td></tr>\n"
        "</table>\n"
        "</body>\n"
        "</html>\n"
    )
