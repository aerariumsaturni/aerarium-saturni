"""Fact-pack deterministico del riepilogo mensile (stadio 1).

Produce il JSON dei FATTI del mese solare chiuso (versione 1 del contratto). Ogni
numero e' calcolato qui (Python/SQL) ed e' tracciabile a una query: l'LLM dello
stadio 2 riceve questo JSON e NON aggiunge numeri (anti-allucinazione).

Proprieta' ferme:
- READ-ONLY: il modulo esegue SOLO SELECT, mai scritture sul DB.
- Ancora temporale ESPLICITA: tutto e' calcolato sul mese richiesto ("AAAA-MM"),
  nessun date.today() dentro il calcolo (testabilita' su date fisse).
- Onesta': campo non calcolabile -> null + spiegazione in meta.note_perimetro;
  sezione non calcolabile -> sezione null. perimetro_completo = nessuna nota.
- SQL compatibile Postgres+sqlite (stesso stile di api/queries.py): query senza
  placeholder (i filtri fini avvengono in Python, i volumi sono minimi).

Riuso (mai modificato):
- analytics/twr.py        -> indice TWR e pulizia input (start-of-day);
- analytics/fire.py       -> numero FIRE e progress;
- analytics/montecarlo.py -> simulate_paths + SEED_DEFAULT per la posizione MC;
- analytics/bank_movements.py -> classificazione movimenti bancari saving rate
  (CONDIVISA con api/queries.py: la copia locale era gia'
  divergente, mai piu' duplicarla).

LOGICA ANCORA DUPLICATA (dichiarata, da unificare quando il layer API non
sara' piu' in modifica parallela):
caricamento NAV/flussi broker, saldo per banca, conversione EUR dei benchmark.
Duplicata da api/queries.py: analytics non importa dal layer API.

Anomalie: regole DETERMINISTICHE (niente AI), parametri con default dichiarati
nelle costanti qui sotto. Ogni anomalia ha una `descrizione` autosufficiente nella
lingua dell'applicazione (APP_LANGUAGE, cataloghi in analytics/locales): l'email e
l'LLM la usano cosi' com'e', senza interpretare `dettagli`. Lo stesso vale per le
frasi di `note_perimetro`, `obiettivi.note`, `salute.buchi_serie` e `salute.note`.

CLI (read-only, credenziali SOLO da variabili d'ambiente / .env git-ignored):
    python -m analytics.monthly_report --mese 2026-06
    # default: il mese solare precedente alla data odierna
"""

from __future__ import annotations

import argparse
import calendar
import json
import re
import statistics
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

from analytics.categorie import colonne_categoria, sql_categoria_effettiva
from analytics.bank_movements import (
    B_CASH_DEPOSIT,
    B_INCOME,
    B_SPENDING,
    coverage_start_month,
    classify_bank_movement,
    sql_fonti_bancarie,
)
from analytics.fire import fire_number, fire_progress
from analytics.montecarlo import SEED_DEFAULT, simulate_paths
from analytics.twr import align_flows, twr_index, twr_return
from analytics.valuta import EUR, Convertitore, carica_serie_nav
from core import clock

_LOCALES = Path(__file__).resolve().parent / "locales"
_catalogo_registrato = False


def _t(key: str, **params: Any) -> str:
    """Frase del fact-pack nella lingua dell'applicazione (APP_LANGUAGE).

    Import locali: il modulo resta importabile (e i suoi calcoli puri usabili) anche
    senza `core/`; il catalogo si registra alla prima frase.
    """
    global _catalogo_registrato
    from core import i18n
    if not _catalogo_registrato:
        i18n.register_catalog_dir(_LOCALES)
        _catalogo_registrato = True
    return i18n.t(key, **params)


def _nome_categoria(stored: str) -> str:
    """Display name of a stored category in the language in use (only for sentences)."""
    from api.language import category_name     # the names live in api/locales
    return category_name(stored)


# ---------------------------------------------------------------------------
# Parametri di default (dichiarati). Tutti sovrascrivibili per keyword.
# ---------------------------------------------------------------------------

# La copertura bancaria PIENA parte dal mese della impostazione COPERTURA_BANCARIA_PIENA_DA
# ('AAAA-MM', via analytics/bank_movements.coverage_start_month(); vuota = nessun mese
# escluso). I mesi precedenti hanno dati parziali e vengono ESCLUSI da medie storiche e
# outlier, con nota di perimetro. Il default si legge a ogni chiamata, non all'import.

# Outlier di categoria: uscite del mese > media storica + SIGMA_OUTLIER deviazioni
# standard (di popolazione), con la categoria presente in almeno MIN_STORIA_MESI
# mesi storici (evita falsi allarmi su categorie apparse 1-2 volte).
SIGMA_OUTLIER = 2.0
MIN_STORIA_MESI = 3

# Duplicati: stesso importo e stessa controparte entro N giorni, entrambe uscite.
GIORNI_DUPLICATO = 3

# Merchant nuovi: controparte mai vista prima con totale mese >= soglia.
SOGLIA_MERCHANT_NUOVO_EUR = 100.0

# Fee nuove: sotto questa soglia una commissione mai vista NON viene flaggata
# (le micro-commissioni Revolut da centesimi sono rumore).
SOGLIA_FEE_NUOVA_EUR = 1.0

# Dati stantii: ultimo snapshot NAV oltre N giorni prima di fine mese.
GIORNI_DATI_STANTII = 5

# Buco nella serie NAV: piu' di N giorni tra due snapshot consecutivi nel mese.
SOGLIA_BUCO_SERIE_GIORNI = 5

# Saldo bancario "abbastanza fresco": scarto tollerato (giorni) tra l'ultimo
# saldo disponibile e la fine del mese prima di dichiararlo in nota perimetro.
TOLLERANZA_SALDO_GIORNI = 3

# FIRE: multiplo delle spese annue (25x = SWR 4%, stesso default di /api/fire)
# e mesi usati per il burn rate (i 3 mesi chiusi piu' recenti, incluso il mese
# del report che e' chiuso per definizione).
MULTIPLO_FIRE = 25.0
MESI_BURN = 3

# Posizione Monte Carlo: banda p25-p75 dei rendimenti mensili simulati
# (bootstrap i.i.d. dei rendimenti giornalieri TWR fino a inizio mese, 21 giorni
# di borsa per mese, seed fisso di analytics/montecarlo). Minimo di rendimenti
# storici perche' il bootstrap abbia senso.
MC_TRAIETTORIE = 10_000
MC_MIN_RENDIMENTI = 20
MC_PCT_BASSA, MC_PCT_ALTA = 25.0, 75.0

# Massimo di voci in spese.top_spese (dal contratto).
TOP_SPESE_MAX = 5

# Fonti dei conti (stesse costanti di api/queries.py — duplicate, vedi header).
_BANK_SQL_A = sql_fonti_bancarie("a")  # perimetro: bank_movements.BANK_SOURCES
_IBKR_SOURCE = "ibkr"

# Benchmark letti da benchmark_prices (duplicato di api/queries._BENCHMARK_SERIES;
# l'elenco degli import vive in connectors/benchmark/config.py). Indici
# MSCI Net Return gia' in EUR (ACWI = mercato globale, USA ≠ S&P 500).
_BENCHMARK_SYMBOLS: tuple[str, ...] = ("MSCI_ACWI_NR_EUR", "MSCI_USA_NR_EUR")

_MESE_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


# ---------------------------------------------------------------------------
# Utilita'
# ---------------------------------------------------------------------------

def _to_date(value: Any) -> date:
    """Normalizza una data DB (sqlite -> str, psycopg -> date) in date."""
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _f(x: Any) -> float | None:
    """Converte in float preservando None (campi DB nullable / Decimal psycopg)."""
    return float(x) if x is not None else None


def _r2(x: float | None) -> float | None:
    """Arrotonda a 2 decimali preservando None (EUR e percentuali in output)."""
    return None if x is None else round(float(x), 2)


def _bounds(mese: str) -> tuple[date, date]:
    """(primo giorno, ultimo giorno) del mese 'AAAA-MM'. ValueError se malformato."""
    m = _MESE_RE.match(mese)
    if not m:
        raise ValueError(
            f"Mese non valido: '{mese}'. Formato atteso 'AAAA-MM' (es. 2026-06)."
        )
    anno, mm = int(m.group(1)), int(m.group(2))
    return date(anno, mm, 1), date(anno, mm, calendar.monthrange(anno, mm)[1])


def _mese_precedente(oggi: date) -> str:
    """Mese solare precedente a `oggi`, formato 'AAAA-MM' (default della CLI)."""
    if oggi.month == 1:
        return f"{oggi.year - 1}-12"
    return f"{oggi.year}-{oggi.month - 1:02d}"


def _ym(d: date) -> str:
    return d.strftime("%Y-%m")


def _mesi_indietro(mese: str, n: int) -> list[str]:
    """Gli n mesi 'AAAA-MM' a ritroso a partire dal mese dato (incluso)."""
    anno, mm = int(mese[:4]), int(mese[5:7])
    out = []
    tot = anno * 12 + (mm - 1)
    for k in range(n):
        t = tot - k
        out.append(f"{t // 12:04d}-{t % 12 + 1:02d}")
    return out


# ---------------------------------------------------------------------------
# Caricamento dati (solo SELECT — il modulo non scrive MAI)
# ---------------------------------------------------------------------------

# il report e' in EUR. Ogni importo si legge con la regola unica di
# analytics/valuta (base DI RIGA -> EUR); sul registro a base EUR e' la colonna
# `_base` invariata, bit per bit. La serie NAV passa dal caricatore unico.

def _conv_eur(conn: Any, conv: Convertitore | None) -> Convertitore:
    return conv if conv is not None else Convertitore.da_db(conn, EUR)


def _eur(conv: Convertitore, nativo: Any, valuta: Any, base: Any, valuta_base: Any,
         d: date) -> float | None:
    """Importo in EUR dalla base di riga; None se la base manca (esclusa)."""
    if base is None:
        return None
    return conv.valore_riga(_f(nativo), valuta, float(base), valuta_base, d)


def _carica_navs(conn: Any, conv: Convertitore | None = None) -> list[tuple[date, float]]:
    """Snapshot NAV in EUR, una riga per data, senza il prefisso a NAV 0: il
    caricatore UNICO di analytics/valuta (lo stesso di api/queries.py)."""
    return carica_serie_nav(conn, _conv_eur(conn, conv))[0]


def _carica_flussi_broker(conn: Any, conv: Convertitore | None = None) -> list[tuple[date, float]]:
    """Depositi/prelievi verso il broker (input TWR, come api/queries.py)."""
    conv = _conv_eur(conn, conv)
    cur = conn.cursor()
    cur.execute(
        "SELECT date, amount_base, amount, currency, base_currency FROM transactions "
        "WHERE category IN ('deposit', 'withdrawal') ORDER BY date"
    )
    out = []
    for r in cur.fetchall():
        d = _to_date(r[0])
        v = _eur(conv, r[2], r[3], r[1], r[4], d)
        if v is not None:
            out.append((d, v))
    return out


def _carica_movimenti_bancari(
    conn: Any, conv: Convertitore | None = None
) -> tuple[list[dict[str, Any]], set[str]]:
    """Movimenti bancari EB con classificazione saving rate.

    Ritorna (righe, valute senza controvalore EUR). Le righe senza amount_base
    sono ESCLUSE e dichiarate (onesta', stesso criterio di get_liquidity).
    """
    conv = _conv_eur(conn, conv)
    # categoria di SPESA = categoria effettiva (precedenza SOLO in
    # analytics/categorie.py), con ripiego sulla tecnica come la chat
    cat_eff = sql_categoria_effettiva(colonne_categoria(conn), "t", fallback_tecnica=True)
    cur = conn.cursor()
    cur.execute(
        "SELECT t.date, t.amount_base, t.currency, t.category, "
        "       t.counterparty, t.description, t.amount, t.base_currency, "
        f"      {cat_eff} "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE {_BANK_SQL_A} "
        "ORDER BY t.date, t.id"
    )
    righe: list[dict[str, Any]] = []
    fx_mancanti: set[str] = set()
    for (raw_date, amount_base, currency, category, counterparty, description,
         amount, valuta_base, categoria_spesa) in cur.fetchall():
        giorno = _to_date(raw_date)
        eur = _eur(conv, amount, currency, amount_base, valuta_base, giorno)
        if eur is None:
            fx_mancanti.add(currency)
            continue
        righe.append({
            "data": giorno,
            "eur": eur,
            "categoria": category,              # tecnica (FEE, CARD_PAYMENT...)
            "categoria_spesa": categoria_spesa,  # effettiva, ripiego tecnica
            "controparte": counterparty,
            "descrizione": description,
            # Classificatore CONDIVISO (analytics/bank_movements): la data
            # attiva la regola del perimetro sui bonifici verso se stesso.
            "bucket": classify_bank_movement(
                eur, category, counterparty, description, giorno
            ),
        })
    return righe, fx_mancanti


def _carica_dividendi(
    conn: Any, conv: Convertitore | None = None
) -> tuple[list[tuple[date, float]], int]:
    """Dividendi e ritenute IBKR (netti = somma con segno). Ritorna (righe, senza_eur)."""
    conv = _conv_eur(conn, conv)
    cur = conn.cursor()
    cur.execute(
        "SELECT t.date, t.amount_base, t.amount, t.currency, t.base_currency "
        "FROM transactions t "
        "JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source = '{_IBKR_SOURCE}' "
        "AND t.category IN ('DIVIDEND', 'DIVIDEND_TAX') "
        "ORDER BY t.date"
    )
    righe: list[tuple[date, float]] = []
    senza_eur = 0
    for raw_date, amount_base, amount, currency, valuta_base in cur.fetchall():
        d = _to_date(raw_date)
        eur = _eur(conv, amount, currency, amount_base, valuta_base, d)
        if eur is None:
            senza_eur += 1
            continue
        righe.append((d, eur))
    return righe, senza_eur


def _carica_saldi_bancari(conn: Any, conv: Convertitore | None = None) -> list[dict[str, Any]]:
    """Tutti gli snapshot di saldo dei conti bancari EB (filtri in Python)."""
    conv = _conv_eur(conn, conv)
    cur = conn.cursor()
    cur.execute(
        "SELECT b.account_id, a.institution, b.currency, b.balance_base, b.as_of_date, "
        "       b.balance, b.base_currency "
        "FROM balances b "
        "JOIN accounts a ON a.id = b.account_id "
        f"WHERE {_BANK_SQL_A}"
    )
    return [
        {
            "account_id": r[0],
            "banca": r[1] or "(banca sconosciuta)",
            "valuta": r[2],
            "eur": _eur(conv, r[5], r[2], r[3], r[6], _to_date(r[4])),
            "al": _to_date(r[4]),
        }
        for r in cur.fetchall()
    ]


def _carica_benchmark_eur(conn: Any, symbol: str) -> list[tuple[date, float]]:
    """Serie prezzi di un benchmark convertita in EUR col tasso BCE piu' recente
    <= data (stessa subquery correlata di api/queries._carica_benchmark_eur).
    Prezzi non convertibili esclusi (non si inventa). `symbol` e' una
    costante interna, inlinata per compatibilita' sqlite/psycopg."""
    cur = conn.cursor()
    cur.execute(
        "SELECT bp.date, bp.close, bp.currency, "
        "       (SELECT fr.rate_to_eur FROM fx_rates fr "
        "        WHERE fr.currency = bp.currency AND fr.date <= bp.date "
        "        ORDER BY fr.date DESC LIMIT 1) AS rate_to_eur "
        "FROM benchmark_prices bp "
        f"WHERE bp.symbol = '{symbol}' "
        "ORDER BY bp.date"
    )
    serie: list[tuple[date, float]] = []
    for raw_date, close, currency, rate in cur.fetchall():
        if (currency or "").strip().upper() == "EUR":
            rate_f: float | None = 1.0
        else:
            rate_f = _f(rate)
        if rate_f is None or rate_f == 0.0:
            continue
        serie.append((_to_date(raw_date), float(close) / rate_f))
    return serie


# ---------------------------------------------------------------------------
# Aggregazioni bancarie
# ---------------------------------------------------------------------------

def _aggrega_mensile(righe: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Aggregati per mese 'AAAA-MM': entrate, uscite, contante e uscite per categoria."""
    per_mese: dict[str, dict[str, Any]] = {}
    for r in righe:
        ym = _ym(r["data"])
        slot = per_mese.setdefault(ym, {
            "entrate": 0.0, "uscite": 0.0, "contante": 0.0, "per_cat": {},
        })
        if r["bucket"] == B_CASH_DEPOSIT:
            slot["entrate"] += r["eur"]
            slot["contante"] += r["eur"]
        elif r["bucket"] == B_INCOME:
            slot["entrate"] += r["eur"]
        elif r["bucket"] == B_SPENDING:
            uscita = -r["eur"]
            slot["uscite"] += uscita
            cat = r.get("categoria_spesa") or r["categoria"] or "(non categorizzato)"
            slot["per_cat"][cat] = slot["per_cat"].get(cat, 0.0) + uscita
        # internal / invested: esclusi da entrate e uscite
    return per_mese


def _classifica_posizione_mc(fattore: float, p25: float, p75: float) -> str:
    """Posizione vs banda p25-p75 dei fattori mensili simulati (bordi = in linea)."""
    if fattore > p75:
        return "avanti"
    if fattore < p25:
        return "indietro"
    return "in linea"


# ---------------------------------------------------------------------------
# Stato operativo del guardiano (fonti manuali, incidenti aperti)
# ---------------------------------------------------------------------------

# Il monitor che non gira da piu' di questo tempo e' esso stesso un incidente da riportare.
MONITOR_FERMO = timedelta(days=1)


def _iso(valore: Any) -> str | None:
    return valore.isoformat() if valore is not None else None


def _banche_della_fonte(conn: Any, provider: Any) -> list[str]:
    """Istituti dei conti alimentati dal provider (per marcare provvisorie le righe di liquidita')."""
    if not provider.data_sources:
        return []
    elenco = ", ".join("'" + sorgente.replace("'", "''") + "'" for sorgente in provider.data_sources)
    cur = conn.cursor()
    cur.execute(
        f"SELECT DISTINCT institution FROM accounts WHERE source IN ({elenco}) "
        "AND institution IS NOT NULL ORDER BY institution"
    )
    return [r[0] for r in cur.fetchall()]


def _stato_operativo(conn: Any, mese: str, momento: datetime) -> tuple[list | None, list]:
    """(fonti manuali, incidenti aperti) per `meta`. Tabelle assenti -> (None, []).
    I testi dell'incidente sintetico `monitor:stale` seguono APP_LANGUAGE.
    Import locali: questo modulo gira anche in immagini senza `core/` (chatservice)."""
    import report  # noqa: F401 — registra i cataloghi di report/locales
    from core import providers, state
    from core.i18n import format_date, t

    fonti = state.manual_sources_status(conn, mese)
    if fonti is not None:
        fonti = [
            {
                "provider_id": f["provider_id"],
                "name": f["name"],
                "last_upload": _iso(f["last_upload"]),
                "last_movement": _iso(f["last_movement"]),
                "complete": f["complete"],
                "banks": _banche_della_fonte(conn, providers.get_provider(f["provider_id"])),
            }
            for f in fonti
        ]

    incidenti = [
        {
            "key": i["key"], "title": i["title"], "detail": i["detail"],
            "fix_steps": i["fix_steps"], "opened_at": _iso(i["opened_at"]),
        }
        for i in state.open_incidents(conn)
    ]
    ultimo = state.last_monitor_run(conn)
    ora = momento.astimezone(timezone.utc)
    if (ultimo is not None and ora - ultimo > MONITOR_FERMO
            and not any(i["key"] == "monitor:stale" for i in incidenti)):
        incidenti.append({
            "key": "monitor:stale",
            "title": t("report.monitor_stale.title"),
            "detail": t("report.monitor_stale.detail", date=format_date(ultimo.date())),
            "fix_steps": t("report.monitor_stale.fix"),
            "opened_at": ultimo.isoformat(),
        })
    return fonti, incidenti


# ---------------------------------------------------------------------------
# Costruzione del fact-pack
# ---------------------------------------------------------------------------

def costruisci_fact_pack(
    conn: Any,
    mese: str,
    *,
    adesso: datetime | None = None,
    copertura_bancaria_piena_da: str | None = None,
    sigma_outlier: float = SIGMA_OUTLIER,
    min_storia_mesi: int = MIN_STORIA_MESI,
    giorni_duplicato: int = GIORNI_DUPLICATO,
    soglia_merchant_nuovo_eur: float = SOGLIA_MERCHANT_NUOVO_EUR,
    soglia_fee_nuova_eur: float = SOGLIA_FEE_NUOVA_EUR,
    giorni_dati_stantii: int = GIORNI_DATI_STANTII,
    soglia_buco_serie_giorni: int = SOGLIA_BUCO_SERIE_GIORNI,
    tolleranza_saldo_giorni: int = TOLLERANZA_SALDO_GIORNI,
    multiplo_fire: float = MULTIPLO_FIRE,
    mc_traiettorie: int = MC_TRAIETTORIE,
    mc_min_rendimenti: int = MC_MIN_RENDIMENTI,
) -> dict[str, Any]:
    """Costruisce il fact-pack del mese solare chiuso `mese` ('AAAA-MM').

    READ-ONLY sul DB (solo SELECT). Contratto del fact-pack: versione 1. Solleva ValueError se
    `mese` e' malformato. `adesso` inietta l'orologio (test); default: ora locale.
    """
    inizio, fine = _bounds(mese)
    fine_prec = inizio - timedelta(days=1)
    if copertura_bancaria_piena_da is None:
        copertura_bancaria_piena_da = coverage_start_month()
    note_perimetro: list[str] = []
    salute_note: list[str] = []

    # Il report e' in EUR: un convertitore per tutta la richiesta.
    conv = Convertitore.da_db(conn, EUR)

    # =========================== PATRIMONIO ================================
    navs = _carica_navs(conn, conv)
    navs_fino_fine = [p for p in navs if p[0] <= fine]
    nav_in_mese = [p for p in navs_fino_fine if p[0] >= inizio]
    flussi_broker = _carica_flussi_broker(conn, conv)

    patrimonio: dict[str, Any] | None = None
    twr_mese: float | None = None          # frazione, non %
    nav_fine_val: float | None = None
    nav_inizio_val: float | None = None
    indice: list[tuple[date, float]] = []

    if nav_in_mese:
        data_fine_snap, nav_fine_val = navs_fino_fine[-1]
        prima = [p for p in navs_fino_fine if p[0] <= fine_prec]
        if prima:
            data_base, nav_inizio_val = prima[-1]
        else:
            data_base, nav_inizio_val = nav_in_mese[0]
            note_perimetro.append(_t(
                "factpack.note.nav_series_from", date=data_base.isoformat(), month=mese))
        flows = align_flows(navs_fino_fine, flussi_broker)
        if len(navs_fino_fine) >= 2 and data_base < data_fine_snap:
            indice = twr_index(navs_fino_fine, flows)
            twr_mese = twr_return(indice, data_base, data_fine_snap)
        else:
            note_perimetro.append(_t("factpack.note.one_snapshot", month=mese))
    else:
        note_perimetro.append(_t("factpack.note.no_snapshot", month=mese))

    versamenti = sum(a for d, a in flussi_broker if inizio <= d <= fine)

    dividendi_righe, div_senza_eur = _carica_dividendi(conn, conv)
    dividendi_netti = sum(a for d, a in dividendi_righe if inizio <= d <= fine)
    if div_senza_eur:
        note_perimetro.append(_t("factpack.note.dividends_no_eur", count=div_senza_eur))

    # =========================== LIQUIDITA' ================================
    saldi = _carica_saldi_bancari(conn, conv)
    fx_saldi: set[str] = set()

    def _saldi_al(target: date) -> dict[str, tuple[float, date]]:
        """Saldo EUR per banca all'ultima data <= target (per conto+valuta)."""
        ultimo: dict[tuple[Any, str], dict[str, Any]] = {}
        for r in saldi:
            if r["al"] > target:
                continue
            key = (r["account_id"], r["valuta"])
            if key not in ultimo or r["al"] > ultimo[key]["al"]:
                ultimo[key] = r
        per_banca: dict[str, tuple[float, date]] = {}
        for r in ultimo.values():
            if r["eur"] is None:
                fx_saldi.add(r["valuta"])   # saldo non convertito: escluso
                continue
            tot, al = per_banca.get(r["banca"], (0.0, r["al"]))
            per_banca[r["banca"]] = (tot + r["eur"], max(al, r["al"]))
        return per_banca

    saldi_fine = _saldi_al(fine)
    liquidita: dict[str, Any] | None = None
    saldo_fine_tot: float | None = None
    if saldi_fine:
        saldo_fine_tot = sum(v for v, _ in saldi_fine.values())
        per_banca_out = sorted(
            ({"banca": b, "saldo_eur": _r2(v)} for b, (v, _) in saldi_fine.items()),
            key=lambda r: r["saldo_eur"],
            reverse=True,
        )
        liquidita = {"saldo_fine_eur": _r2(saldo_fine_tot), "per_banca": per_banca_out}
        for banca, (_v, al) in sorted(saldi_fine.items()):
            salute_note.append(_t("factpack.health.balance_at", bank=banca, date=al.isoformat()))
            gap = (fine - al).days
            if gap > tolleranza_saldo_giorni:
                note_perimetro.append(_t(
                    "factpack.note.balance_stale", bank=banca, date=al.isoformat(), days=gap))
    else:
        note_perimetro.append(_t("factpack.note.no_balances", month=mese))
    if fx_saldi:
        note_perimetro.append(_t(
            "factpack.note.balances_no_eur", currencies=", ".join(sorted(fx_saldi))))

    # ============================== SPESE ==================================
    movimenti, fx_mov = _carica_movimenti_bancari(conn, conv)
    if fx_mov:
        note_perimetro.append(_t(
            "factpack.note.movements_no_eur", currencies=", ".join(sorted(fx_mov))))
    per_mese_bank = _aggrega_mensile(movimenti)
    mesi_con_dati = sorted(per_mese_bank)

    mesi_esclusi = [m for m in mesi_con_dati if m < copertura_bancaria_piena_da]
    if mesi_esclusi:
        # Con molti mesi esclusi (import storico) l'elenco puntuale diventa
        # illeggibile: oltre 3 si compatta in un intervallo.
        if len(mesi_esclusi) > 3:
            elenco = _t("factpack.months_range", first=mesi_esclusi[0],
                        last=mesi_esclusi[-1], count=len(mesi_esclusi))
        else:
            elenco = ", ".join(mesi_esclusi)
        note_perimetro.append(_t(
            "factpack.note.partial_coverage_months", months=elenco,
            since=copertura_bancaria_piena_da))
    if mese < copertura_bancaria_piena_da and mese in mesi_con_dati:
        note_perimetro.append(_t(
            "factpack.note.month_before_coverage", month=mese,
            since=copertura_bancaria_piena_da))

    # Mesi storici per medie/outlier: prima del mese, con dati, copertura piena.
    storia_mesi = [
        m for m in mesi_con_dati if copertura_bancaria_piena_da <= m < mese
    ]

    spese: dict[str, Any] | None = None
    mese_bank = per_mese_bank.get(mese)
    if mese_bank is not None:
        entrate = mese_bank["entrate"]
        uscite = mese_bank["uscite"]
        saving = ((entrate - uscite) / entrate * 100.0) if entrate > 0 else None

        # Saving rate medio storico: aggregato (ΣE−ΣU)/ΣE sui mesi storici
        # (stessa convenzione di get_savings.avg_saving_rate: i mesi pesano
        # per le loro entrate reali).
        tot_e = sum(per_mese_bank[m]["entrate"] for m in storia_mesi)
        tot_u = sum(per_mese_bank[m]["uscite"] for m in storia_mesi)
        saving_medio = ((tot_e - tot_u) / tot_e * 100.0) if tot_e > 0 else None

        storia_ok = len(storia_mesi) >= min_storia_mesi
        if not storia_ok and mesi_con_dati:
            note_perimetro.append(_t(
                "factpack.note.short_history", count=len(storia_mesi), minimum=min_storia_mesi))

        per_categoria = []
        for cat, eur in sorted(mese_bank["per_cat"].items(),
                               key=lambda kv: kv[1], reverse=True):
            media = delta = None
            if storia_ok:
                valori = [per_mese_bank[m]["per_cat"].get(cat, 0.0)
                          for m in storia_mesi]
                media = statistics.mean(valori)
                if media > 0:
                    delta = (eur - media) / media * 100.0
            per_categoria.append({
                "categoria": cat,
                "eur": _r2(eur),
                "media_storica_eur": _r2(media),
                "delta_pct": _r2(delta),
            })

        top = sorted(
            (r for r in movimenti
             if r["bucket"] == B_SPENDING and inizio <= r["data"] <= fine),
            key=lambda r: r["eur"],    # eur negativo: il piu' negativo per primo
        )[:TOP_SPESE_MAX]
        top_spese = [
            {"data": r["data"].isoformat(), "controparte": r["controparte"],
             "eur": _r2(-r["eur"])}
            for r in top
        ]

        spese = {
            "entrate_eur": _r2(entrate),
            "uscite_eur": _r2(uscite),
            "netto_eur": _r2(entrate - uscite),
            "saving_rate_pct": _r2(saving),
            "saving_rate_medio_pct": _r2(saving_medio),
            "per_categoria": per_categoria,
            "top_spese": top_spese,
        }
    else:
        note_perimetro.append(_t("factpack.note.no_movements", month=mese))

    # ============================ OBIETTIVI ================================
    obiettivi_note: list[str] = []

    # Burn rate: media uscite dei 3 mesi chiusi piu' recenti (incluso il mese
    # del report) con dati e copertura piena — stessa convenzione di /api/fire
    # ma ancorata al mese del report, non a oggi.
    mesi_burn = [
        m for m in _mesi_indietro(mese, MESI_BURN)
        if m in per_mese_bank and m >= copertura_bancaria_piena_da
    ]
    burn = (
        sum(per_mese_bank[m]["uscite"] for m in mesi_burn) / len(mesi_burn)
        if mesi_burn else None
    )

    fire_target = progress_fine = delta_pp = None
    if burn is not None and burn > 0:
        fire_target = fire_number(burn * 12.0, multiplo_fire)
        obiettivi_note.append(_t(
            "factpack.goal.fire_number", burn=f"{burn:.2f}",
            months=", ".join(sorted(mesi_burn)), multiple=f"{multiplo_fire:g}"))
    else:
        nota = _t("factpack.goal.fire_unavailable", count=MESI_BURN)
        obiettivi_note.append(nota)
        note_perimetro.append(nota)

    if fire_target is not None and nav_fine_val is not None:
        pat_fine = nav_fine_val + (saldo_fine_tot or 0.0)
        progress_fine = fire_progress(pat_fine, fire_target) * 100.0
        if saldo_fine_tot is None:
            obiettivi_note.append(_t("factpack.goal.wealth_nav_only"))
        else:
            obiettivi_note.append(_t("factpack.goal.wealth_nav_and_cash"))
        # Delta del mese: stesso numero FIRE, patrimonio a inizio mese.
        saldi_inizio = _saldi_al(fine_prec)
        liq_inizio = 0.0
        banche_mancanti: list[str] = []
        if saldo_fine_tot is not None:
            for banca, (v_fine, _al) in saldi_fine.items():
                if banca in saldi_inizio:
                    liq_inizio += saldi_inizio[banca][0]
                else:
                    liq_inizio += v_fine   # fallback dichiarato
                    banche_mancanti.append(banca)
        if banche_mancanti:
            obiettivi_note.append(_t(
                "factpack.goal.start_cash_missing", banks=", ".join(sorted(banche_mancanti))))
        if nav_inizio_val is not None:
            pat_inizio = nav_inizio_val + liq_inizio
            delta_pp = (pat_fine - pat_inizio) / fire_target * 100.0
    elif fire_target is not None:
        obiettivi_note.append(_t("factpack.goal.progress_unavailable"))

    # Posizione Monte Carlo: fattore mese TWR vs banda p25-p75 dei fattori
    # mensili simulati (bootstrap dei rendimenti giornalieri PRIMA del mese:
    # il piano com'era noto a inizio mese, seed fisso di Monte Carlo).
    montecarlo_posizione: str | None = None
    indice_pre = [p for p in indice if p[0] <= fine_prec]
    rendimenti_pre = [
        indice_pre[i][1] / indice_pre[i - 1][1] - 1.0
        for i in range(1, len(indice_pre))
    ]
    if twr_mese is not None and len(rendimenti_pre) >= mc_min_rendimenti:
        paths = simulate_paths(
            w0=1.0,
            rendimenti_giornalieri=rendimenti_pre,
            contributo_mensile=0.0,
            mesi=1,
            traiettorie=mc_traiettorie,
            seed=SEED_DEFAULT,
        )
        fattori = paths[1]
        p_basso, p_alto = np.percentile(fattori, [MC_PCT_BASSA, MC_PCT_ALTA])
        fattore_reale = 1.0 + twr_mese
        montecarlo_posizione = _classifica_posizione_mc(
            fattore_reale, float(p_basso), float(p_alto)
        )
        obiettivi_note.append(_t(
            "factpack.goal.mc_position", factor=f"{fattore_reale:.4f}",
            low=f"{MC_PCT_BASSA:g}", high=f"{MC_PCT_ALTA:g}",
            p_low=f"{p_basso:.4f}", p_high=f"{p_alto:.4f}", paths=mc_traiettorie,
            returns=len(rendimenti_pre), until=indice_pre[-1][0].isoformat(),
            seed=SEED_DEFAULT))
    else:
        nota = _t(
            "factpack.goal.mc_not_computed",
            reason=(
                _t("factpack.goal.mc_few_returns", count=len(rendimenti_pre),
                   minimum=mc_min_rendimenti)
                if twr_mese is not None
                else _t("factpack.goal.mc_no_twr")
            ),
        )
        obiettivi_note.append(nota)
        note_perimetro.append(nota)

    obiettivi = {
        "fire_target_eur": _r2(fire_target),
        "fire_progress_pct": _r2(progress_fine),
        "fire_progress_delta_pp_mese": _r2(delta_pp),
        "montecarlo_posizione": montecarlo_posizione,
        "note": " ".join(obiettivi_note) if obiettivi_note else None,
    }

    # ============================ BENCHMARK ================================
    benchmark: list[dict[str, Any]] = []
    bench_mancanti: list[str] = []
    for symbol in _BENCHMARK_SYMBOLS:
        serie = _carica_benchmark_eur(conn, symbol)
        base = next((p for p in reversed(serie) if p[0] <= fine_prec), None)
        chiusura = next(
            (p for p in reversed(serie) if inizio <= p[0] <= fine), None
        )
        if base is None or chiusura is None or base[1] == 0.0:
            bench_mancanti.append(symbol)
            continue
        rendimento = (chiusura[1] / base[1] - 1.0) * 100.0
        delta_bench = (
            rendimento - twr_mese * 100.0 if twr_mese is not None else None
        )
        benchmark.append({
            "simbolo": symbol,
            "rendimento_mese_pct": _r2(rendimento),
            # Convenzione: benchmark − portafoglio (>0 = il benchmark ha reso
            # di piu' del portafoglio nel mese).
            "delta_vs_portafoglio_pp": _r2(delta_bench),
        })
    if bench_mancanti:
        note_perimetro.append(_t(
            "factpack.note.benchmarks_missing", symbols=", ".join(bench_mancanti)))

    if nav_in_mese:
        delta_eur = (
            nav_fine_val - nav_inizio_val
            if nav_fine_val is not None and nav_inizio_val is not None else None
        )
        patrimonio = {
            "nav_inizio_eur": _r2(nav_inizio_val),
            "nav_fine_eur": _r2(nav_fine_val),
            "delta_eur": _r2(delta_eur),
            "delta_pct": _r2(
                delta_eur / nav_inizio_val * 100.0
                if delta_eur is not None and nav_inizio_val else None
            ),
            "twr_mese_pct": _r2(twr_mese * 100.0 if twr_mese is not None else None),
            "versamenti_eur": _r2(versamenti),
            "dividendi_netti_eur": _r2(dividendi_netti),
            "patrimonio_totale_fine_eur": _r2(
                (nav_fine_val or 0.0) + (saldo_fine_tot or 0.0)
                if nav_fine_val is not None else None
            ),
            "benchmark": benchmark,
        }

    # ============================= SALUTE ==================================
    ultimo_snapshot: date | None = navs_fino_fine[-1][0] if navs_fino_fine else None
    giorni_scoperti: int | None = (
        (fine - ultimo_snapshot).days if ultimo_snapshot is not None else None
    )
    buchi_serie: list[str] = []
    for i in range(1, len(navs_fino_fine)):
        d1, d2 = navs_fino_fine[i - 1][0], navs_fino_fine[i][0]
        gap = (d2 - d1).days
        if d2 >= inizio and gap > soglia_buco_serie_giorni:
            buchi_serie.append(_t(
                "factpack.health.nav_gap", start=d1.isoformat(), end=d2.isoformat(), days=gap))
    if giorni_scoperti is not None and giorni_scoperti > giorni_dati_stantii:
        note_perimetro.append(_t(
            "factpack.note.nav_uncovered", date=ultimo_snapshot.isoformat(),
            days=giorni_scoperti))

    salute = {
        "ultimo_snapshot_nav": (
            ultimo_snapshot.isoformat() if ultimo_snapshot else None
        ),
        "giorni_scoperti_fine_mese": giorni_scoperti,
        "buchi_serie": buchi_serie,
        "note": salute_note,
    }

    # ============================ ANOMALIE =================================
    anomalie: list[dict[str, Any]] = []
    mese_rows = [r for r in movimenti if inizio <= r["data"] <= fine]

    # --- categoria_outlier: uscite mese > media storica + kσ ----------------
    if mese_bank is not None and len(storia_mesi) >= min_storia_mesi:
        for cat, eur in sorted(mese_bank["per_cat"].items(),
                               key=lambda kv: kv[1], reverse=True):
            valori = [per_mese_bank[m]["per_cat"].get(cat, 0.0)
                      for m in storia_mesi]
            presenze = sum(1 for v in valori if v > 0)
            if presenze < min_storia_mesi:
                continue   # categoria troppo giovane: niente statistica
            media = statistics.mean(valori)
            dev = statistics.pstdev(valori)
            soglia = media + sigma_outlier * dev
            if eur > soglia:
                anomalie.append({
                    "tipo": "categoria_outlier",
                    "severita": "attenzione",
                    "descrizione": _t(
                        "factpack.anomaly.category_outlier", category=_nome_categoria(cat), month=mese,
                        eur=f"{eur:.2f}", mean=f"{media:.2f}", sigma=f"{sigma_outlier:g}",
                        threshold=f"{soglia:.2f}", months=len(valori)),
                    "dettagli": {
                        "categoria": cat,
                        "eur": _r2(eur),
                        "media_storica_eur": _r2(media),
                        "deviazione_std_eur": _r2(dev),
                        "soglia_eur": _r2(soglia),
                        "mesi_storia": len(valori),
                    },
                })

    # --- duplicato: stesso importo+controparte entro N giorni, entrambe uscite
    finestra_inizio = inizio - timedelta(days=giorni_duplicato)
    candidati = [
        r for r in movimenti
        if r["bucket"] == B_SPENDING
        and (r["controparte"] or "").strip()
        and finestra_inizio <= r["data"] <= fine
    ]
    gruppi: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for r in candidati:
        chiave = (r["controparte"].strip().upper(), round(-r["eur"] * 100))
        gruppi.setdefault(chiave, []).append(r)
    for (_cp, _cents), rows in sorted(gruppi.items()):
        rows.sort(key=lambda r: r["data"])
        for r1, r2 in zip(rows, rows[1:]):
            distanza = (r2["data"] - r1["data"]).days
            in_mese = r1["data"] >= inizio or r2["data"] >= inizio
            if distanza <= giorni_duplicato and in_mese:
                importo = -r1["eur"]
                anomalie.append({
                    "tipo": "duplicato",
                    "severita": "attenzione",
                    "descrizione": _t(
                        "factpack.anomaly.duplicate", amount=f"{importo:.2f}",
                        counterparty=r1["controparte"], first=r1["data"].isoformat(),
                        second=r2["data"].isoformat(), distance=distanza),
                    "dettagli": {
                        "controparte": r1["controparte"],
                        "eur": _r2(importo),
                        "date": [r1["data"].isoformat(), r2["data"].isoformat()],
                    },
                })

    # --- fee_nuova: categoria FEE mai vista prima (controparte/descrizione) --
    def _chiave_fee(r: dict[str, Any]) -> str:
        return (
            (r["controparte"] or r["descrizione"] or "(sconosciuta)")
        ).strip().upper()

    fee_note_prima = {
        _chiave_fee(r) for r in movimenti
        if (r["categoria"] or "").strip().upper() == "FEE" and r["data"] < inizio
    }
    fee_viste_nel_mese: set[str] = set()
    for r in mese_rows:
        if (r["categoria"] or "").strip().upper() != "FEE" or r["eur"] >= 0:
            continue
        # Soglia minima: con lo storico Buddy le chiavi fee sono
        # descrizioni quasi uniche, quindi ogni micro-commissione in valuta
        # (es. 0,02 €) rischia di riproporsi come "nuova". Sotto soglia si ignora.
        if -r["eur"] < soglia_fee_nuova_eur:
            continue
        chiave = _chiave_fee(r)
        if chiave in fee_note_prima or chiave in fee_viste_nel_mese:
            continue
        fee_viste_nel_mese.add(chiave)
        etichetta = r["controparte"] or r["descrizione"] or _t("factpack.unknown_label")
        anomalie.append({
            "tipo": "fee_nuova",
            "severita": "attenzione",
            "descrizione": _t(
                "factpack.anomaly.new_fee", label=etichetta, date=r["data"].isoformat(),
                amount=f"{-r['eur']:.2f}"),
            "dettagli": {
                "chiave": chiave,
                "eur": _r2(-r["eur"]),
                "data": r["data"].isoformat(),
            },
        })

    # --- merchant_nuovo: controparte mai vista con totale mese >= soglia -----
    controparti_prima = {
        (r["controparte"] or "").strip().upper()
        for r in movimenti if r["data"] < inizio and (r["controparte"] or "").strip()
    }
    nuovi: dict[str, dict[str, Any]] = {}
    for r in mese_rows:
        cp = (r["controparte"] or "").strip()
        if not cp or r["bucket"] != B_SPENDING:
            continue
        if cp.upper() in controparti_prima:
            continue
        slot = nuovi.setdefault(cp.upper(), {"nome": cp, "eur": 0.0, "n": 0,
                                             "prima_data": r["data"]})
        slot["eur"] += -r["eur"]
        slot["n"] += 1
    for slot in sorted(nuovi.values(), key=lambda s: -s["eur"]):
        if slot["eur"] < soglia_merchant_nuovo_eur:
            continue
        anomalie.append({
            "tipo": "merchant_nuovo",
            "severita": "info",
            "descrizione": _t(
                "factpack.anomaly.new_merchant", name=slot["nome"], month=mese,
                count=slot["n"], total=f"{slot['eur']:.2f}",
                threshold=f"{soglia_merchant_nuovo_eur:.0f}"),
            "dettagli": {
                "controparte": slot["nome"],
                "eur": _r2(slot["eur"]),
                "movimenti": slot["n"],
                "soglia_eur": _r2(soglia_merchant_nuovo_eur),
            },
        })

    # --- dati_stantii: NAV assente o troppo vecchio a fine mese --------------
    if ultimo_snapshot is None:
        anomalie.append({
            "tipo": "dati_stantii",
            "severita": "attenzione",
            "descrizione": _t("factpack.anomaly.stale_none", month=mese),
            "dettagli": {"ultimo_snapshot_nav": None,
                         "soglia_giorni": giorni_dati_stantii},
        })
    elif giorni_scoperti is not None and giorni_scoperti > giorni_dati_stantii:
        anomalie.append({
            "tipo": "dati_stantii",
            "severita": "attenzione",
            "descrizione": _t(
                "factpack.anomaly.stale_old", date=ultimo_snapshot.isoformat(),
                days=giorni_scoperti, month=mese, threshold=giorni_dati_stantii),
            "dettagli": {
                "ultimo_snapshot_nav": ultimo_snapshot.isoformat(),
                "giorni": giorni_scoperti,
                "soglia_giorni": giorni_dati_stantii,
            },
        })

    # =============================== META ==================================
    momento = adesso if adesso is not None else datetime.now().astimezone()
    fonti_manuali, incidenti_aperti = _stato_operativo(conn, mese, momento)
    note_uniche: list[str] = []
    for n in note_perimetro:
        if n not in note_uniche:
            note_uniche.append(n)

    return {
        "meta": {
            "mese": mese,
            "generato_il": momento.isoformat(),
            "perimetro_completo": not note_uniche,
            "note_perimetro": note_uniche,
            "manual_sources": fonti_manuali,
            "open_incidents": incidenti_aperti,
        },
        "patrimonio": patrimonio,
        "liquidita": liquidita,
        "spese": spese,
        "obiettivi": obiettivi,
        "salute": salute,
        "anomalie": anomalie,
    }


# ---------------------------------------------------------------------------
# CLI: python -m analytics.monthly_report [--mese AAAA-MM]
# ---------------------------------------------------------------------------

def _load_dotenv() -> None:
    """Carica .env se python-dotenv e' installato (stesso pattern dei connettori)."""
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass


def _pg_conninfo() -> dict[str, str]:
    """Parametri di connessione Postgres dalle variabili d'ambiente
    (nessun segreto nel codice; .env e' git-ignored)."""
    import os

    mancanti = [
        k for k in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")
        if not os.environ.get(k)
    ]
    if mancanti:
        raise RuntimeError(
            f"Variabili d'ambiente mancanti: {', '.join(mancanti)} "
            "(vanno definite in .env, mai nel codice)."
        )
    return {
        "host": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        "port": os.environ.get("POSTGRES_PORT", "5432"),
        "user": os.environ["POSTGRES_USER"],
        "password": os.environ["POSTGRES_PASSWORD"],
        "dbname": os.environ["POSTGRES_DB"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m analytics.monthly_report",
        description=(
            "Stampa il fact-pack JSON del riepilogo mensile (read-only sul DB). "
            "Il contratto dei dati e' la versione 1 del fact-pack."
        ),
    )
    parser.add_argument(
        "--mese",
        help="Mese solare chiuso, formato AAAA-MM (default: il mese precedente).",
    )
    parser.add_argument(
        "--indent", type=int, default=2,
        help="Indentazione del JSON in output (default: 2).",
    )
    args = parser.parse_args(argv)

    mese = args.mese or _mese_precedente(clock.today())
    _load_dotenv()

    try:
        conninfo = _pg_conninfo()
    except RuntimeError as exc:
        print(f"ERRORE config: {exc}", file=sys.stderr)
        return 2

    try:
        import psycopg

        with psycopg.connect(**conninfo) as conn:
            conn.read_only = True   # cintura di sicurezza: la sessione non scrive
            fact_pack = costruisci_fact_pack(conn, mese)
    except ValueError as exc:
        print(f"ERRORE input: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # connessione/DB: fallire in modo pulito, non silenzioso
        print(f"ERRORE DB: {exc}", file=sys.stderr)
        return 3

    print(json.dumps(fact_pack, ensure_ascii=False, indent=args.indent))
    return 0


if __name__ == "__main__":
    sys.exit(main())
