# Chat coi propri dati (v1 CLI) — architettura anti-allucinazione.
#
# I NUMERI li calcola SOLO il database (l'LLM spiega, non calcola):
#   [stadio 1] routing    → l'LLM sceglie UNO strumento dal CATALOGO e i suoi
#                           parametri (risposta SOLO JSON, validata qui: strumento
#                           ignoto o parametri fuori dominio = errore pulito);
#   [esecuzione]          → la funzione dello strumento gira sul DB in read-only
#                           (riusa api/queries.py dove esiste; le query nuove sono
#                           SELECT puri, bilingui Postgres/SQLite);
#   [stadio 2] spiegazione→ l'LLM commenta in 2-5 frasi citando SOLO i numeri del
#                           JSON risultato. FAIL-SOFT: se lo stadio 2 esplode, i
#                           dati JSON escono comunque (prima i dati, poi la prosa).
#
# Privacy: nei prompt verso l'LLM non passano MAI numeri di conto/IBAN — solo id riga,
# data, importo, controparte, descrizione, categoria (i campi selezionati dalle
# query sono una whitelist; i nomi/identificativi dei conti non vengono letti).
#
# CLI:
#   python -m ai.chat "domanda" [--json] [--range R] [--da AAAA-MM-GG] [--a AAAA-MM-GG]
# Connessione: Postgres read-only via .env (stesso pattern di report/run.py).
# Exit code: 0 ok (anche "nessuno strumento adatto"), 2 configurazione/motore,
#            3 routing (stadio 1), 4 DB/esecuzione.

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date
from decimal import Decimal
from typing import Any, Callable

from analytics.categorie import CATEGORIE, colonne_categoria, descrivi_fonte, sql_categoria_effettiva
from ai.dsl import ErroreRouting  # definita in ai/dsl.py (layer basso); qui re-esportata
from ai.dsl import interroga as _dsl_interroga
from ai.dsl import valida_intento
from ai.llm import MotoreTesto, crea_motore_testo, genera_json
from api import queries
from api.language import category_name, current_language
from api.queries import (
    get_dividends,
    get_fire,
    get_liquidity,
    get_montecarlo,
    get_savings,
    get_summary,
)
from core import clock

# Un'unica verità coi layer esistenti (nessuna copia che possa divergere):
# range ammessi e perimetro bancario sono quelli del data-layer API.
_RANGE_VALIDI = queries._RANGE_VALIDI          # {1M, 6M, YTD, 1A, MAX}
_BANK_SQL_A = queries._BANK_SQL_A              # perimetro bancario (bank_movements.BANK_SOURCES)
# Alias tollerati in ingresso (l'LLM o l'utente possono scrivere all'inglese).
_RANGE_ALIAS = {"1Y": "1A", "12M": "1A"}

# Limiti di sanità dei parametri interi (n righe restituite).
_N_MIN, _N_MAX = 1, 100


# ---------------------------------------------------------------------------
# Utilità
# ---------------------------------------------------------------------------

def _f(x: Any) -> float | None:
    """Converte in float preservando None (campi DB nullable)."""
    return float(x) if x is not None else None


def _sanifica(x: Any) -> Any:
    """Rende un risultato serializzabile in JSON standard: date → ISO,
    Decimal → float, NaN/inf → None (json.dumps produrrebbe 'NaN', non-JSON)."""
    if isinstance(x, dict):
        return {k: _sanifica(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_sanifica(v) for v in x]
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    if isinstance(x, Decimal):
        return float(x)
    if isinstance(x, date):
        return x.isoformat()
    return x


def _e_sqlite(conn: Any) -> bool:
    """True se la connessione è sqlite3 (test); False = psycopg (produzione)."""
    return type(conn).__module__.split(".")[0] == "sqlite3"



# ---------------------------------------------------------------------------
# Strumenti SQL read-only (i tre non coperti da api/queries.py)
# ---------------------------------------------------------------------------
# NB sui parametri nel testo SQL: le date sono ri-serializzate da oggetti date
# (solo cifre e trattini: nessuna injection possibile) e n è un int validato,
# quindi si inlinano — stesso SQL per entrambi i dialetti. Il testo libero
# `testo` invece è SEMPRE parametrizzato (placeholder del driver).

def spese_per_categoria(conn: Any, da: date, a: date) -> dict[str, Any]:
    """Uscite bancarie per categoria nel periodo [da, a], in EUR (amount_base).

    Perimetro: SOLO conti bancari EB (stesso perimetro spese di get_liquidity /
    get_savings: i prelievi IBKR non sono consumo). Categoria: la categoria EFFETTIVA
    (manuale > regola > ai, decisa in analytics/categorie.py) dove valorizzata,
    altrimenti category — la fonte usata è dichiarata nel risultato. Righe senza
    controvalore EUR escluse e contate.
    """
    colonne = colonne_categoria(conn)
    col = sql_categoria_effettiva(colonne, "t", fallback_tecnica=True)
    filtro = (
        "FROM transactions t JOIN accounts a ON a.id = t.account_id "
        f"WHERE {_BANK_SQL_A} AND t.amount < 0 "
        f"AND t.date >= '{da.isoformat()}' AND t.date <= '{a.isoformat()}' "
    )
    cur = conn.cursor()
    cur.execute(
        f"SELECT COALESCE({col}, '(non categorizzato)') AS categoria, "
        "       SUM(-t.amount_base) AS spesa_eur, COUNT(*) AS movimenti "
        + filtro
        + "AND t.amount_base IS NOT NULL "
        # amount_base e' nella valuta base DI RIGA; la somma resta omogenea
        # in EUR (le righe a base diversa si escludono e si contano qui sotto)
        "AND t.base_currency = 'EUR' "
        "GROUP BY 1 ORDER BY 2 DESC"
    )
    categorie = [
        {"categoria": r[0], "spesa_eur": float(r[1]), "movimenti": int(r[2])}
        for r in cur.fetchall()
    ]
    # Onestà: le uscite senza controvalore EUR (o a base non EUR) non
    # si sommano, si dichiarano.
    cur.execute(
        f"SELECT COUNT(*) {filtro} AND (t.amount_base IS NULL OR t.base_currency <> 'EUR')"
    )
    esclusi = int(cur.fetchone()[0])

    return {
        "da": da.isoformat(),
        "a": a.isoformat(),
        "categorie": categorie,
        "totale_spese_eur": sum(c["spesa_eur"] for c in categorie),
        "fonte_categoria": descrivi_fonte(colonne, fallback_tecnica=True),
        "perimetro": "solo conti bancari (uscite di consumo); importi in EUR",
        "esclusi_senza_eur": esclusi,
    }


def top_controparti(conn: Any, da: date, a: date, n: int = 10) -> dict[str, Any]:
    """Le n controparti con più uscite bancarie nel periodo [da, a], in EUR.

    Stesso perimetro di spese_per_categoria (soli conti bancari EB, amount < 0).
    """
    cur = conn.cursor()
    cur.execute(
        "SELECT COALESCE(t.counterparty, '(controparte sconosciuta)') AS controparte, "
        "       SUM(-t.amount_base) AS uscite_eur, COUNT(*) AS movimenti "
        "FROM transactions t JOIN accounts a ON a.id = t.account_id "
        f"WHERE {_BANK_SQL_A} AND t.amount < 0 "
        f"AND t.date >= '{da.isoformat()}' AND t.date <= '{a.isoformat()}' "
        "AND t.amount_base IS NOT NULL "
        "AND t.base_currency = 'EUR' "   # somma omogenea in EUR
        f"GROUP BY 1 ORDER BY 2 DESC LIMIT {int(n)}"
    )
    controparti = [
        {"controparte": r[0], "uscite_eur": float(r[1]), "movimenti": int(r[2])}
        for r in cur.fetchall()
    ]
    return {
        "da": da.isoformat(),
        "a": a.isoformat(),
        "n_max": int(n),
        "controparti": controparti,
        "perimetro": "solo conti bancari (uscite di consumo); importi in EUR",
    }


def movimenti(
    conn: Any, da: date, a: date, testo: str | None = None, n: int = 20
) -> dict[str, Any]:
    """Ultimi n movimenti nel periodo [da, a], da TUTTE le fonti (banche e broker),
    con filtro opzionale case-insensitive su controparte/descrizione.

    Privacy: si selezionano SOLO i campi ammessi nei prompt (id riga, data, importo,
    valuta, controvalore EUR, controparte, descrizione, categoria) — mai
    identificativi di conto.
    """
    sql = (
        "SELECT t.id, t.date, t.amount, t.currency, t.amount_base, "
        "       t.counterparty, t.description, t.category, t.base_currency "
        "FROM transactions t "
        f"WHERE t.date >= '{da.isoformat()}' AND t.date <= '{a.isoformat()}' "
    )
    parametri: list[Any] = []
    if testo:
        # Testo libero: SEMPRE parametrizzato (placeholder del driver, mai inline).
        # LIKE è già case-insensitive in sqlite; su Postgres serve ILIKE.
        segnaposto = "?" if _e_sqlite(conn) else "%s"
        operatore = "LIKE" if _e_sqlite(conn) else "ILIKE"
        sql += (
            f"AND (t.counterparty {operatore} {segnaposto} "
            f"OR t.description {operatore} {segnaposto}) "
        )
        parametri = [f"%{testo}%", f"%{testo}%"]
    sql += f"ORDER BY t.date DESC, t.id DESC LIMIT {int(n)}"

    cur = conn.cursor()
    cur.execute(sql, parametri)
    righe = [
        {
            "id": r[0],
            "data": queries._to_date(r[1]).isoformat(),
            "importo": float(r[2]),
            "valuta": r[3],
            # None se cambio mancante o base non EUR (onestà)
            "importo_eur": _f(r[4]) if (r[8] or "").upper() == "EUR" else None,
            "controparte": r[5],
            "descrizione": r[6],
            "categoria": r[7],
        }
        for r in cur.fetchall()
    ]
    return {
        "da": da.isoformat(),
        "a": a.isoformat(),
        "testo": testo,
        "n_max": int(n),
        "movimenti": righe,
        "perimetro": "tutte le fonti (conti bancari e broker)",
    }


# ---------------------------------------------------------------------------
# Catalogo degli strumenti (unica superficie che l'LLM può invocare)
# ---------------------------------------------------------------------------

def _p_range(default: str) -> dict[str, Any]:
    return {
        "tipo": "range",
        "descrizione": f"finestra temporale, una tra {sorted(_RANGE_VALIDI)}",
        "default": default,
    }


def _p_data(descrizione: str) -> dict[str, Any]:
    return {"tipo": "data", "descrizione": f"{descrizione} (AAAA-MM-GG)",
            "obbligatorio": True}


def _p_intero(default: int, descrizione: str) -> dict[str, Any]:
    return {"tipo": "intero", "descrizione": descrizione,
            "default": default, "min": _N_MIN, "max": _N_MAX}


def _p_testo(descrizione: str) -> dict[str, Any]:
    return {"tipo": "testo", "descrizione": descrizione, "default": None}


# Schema dell'intento dello strumento `interroga` (ciò che il router deve sapere
# per costruire la query strutturata: campi, operatori, esempi). Solo dati.
_SCHEMA_INTENTO = {
    "perimetro": "banca | broker | tutto (default tutto)",
    "segno": "uscite | entrate | tutto (default tutto)",
    "periodo": {"da": "AAAA-MM-GG", "a": "AAAA-MM-GG"},
    "filtri": [{"campo": "importo|importo_eur|data|valuta|controparte|descrizione|categoria|ricorrente",
                "op": "= | != | < | <= | > | >= | contiene | in", "valore": "<valore o lista per 'in'>"}],
    "aggregazione": {"metrica": "somma | conteggio | media",
                     "per": "categoria | controparte | valuta | ricorrente"},
    "ordina": {"campo": "un campo, oppure importo_assoluto (magnitudine) in modo righe, "
                        "oppure valore/il campo di 'per' in modo aggregato",
               "verso": "asc | desc"},
    "limite": "intero 1..100 (default 20)",
    # dichiarato al router, cosi' non promette numeri che non ci sono
    "_valuta": ("importo_eur e' amount_base, espresso nella valuta base_currency DI RIGA; "
                "l'interrogazione considera SOLO le righe a base EUR (filtro sempre "
                "applicato) e dichiara le altre in esclusi_base_non_eur"),
    "_esempi": [
        {"domanda": "la spesa più grande",
         "intento": {"segno": "uscite", "ordina": {"campo": "importo_assoluto", "verso": "desc"}, "limite": 1}},
        {"domanda": "quanto ho speso per categoria a giugno",
         "intento": {"perimetro": "banca", "segno": "uscite",
                     "periodo": {"da": "2026-06-01", "a": "2026-06-30"},
                     "aggregazione": {"metrica": "somma", "per": "categoria"}}},
    ],
}


# nome → descrizione (per il prompt), parametri (spec di validazione),
# funzione(conn, parametri_validati) → dict risultato.
CATALOGO: dict[str, dict[str, Any]] = {
    "riepilogo": {
        "descrizione": (
            "Sintesi del portafoglio investimenti (broker): patrimonio (NAV), "
            "versato netto, guadagno, rendimento TWR e XIRR, variazione a 30 giorni."
        ),
        "parametri": {"range": _p_range("YTD")},
        "funzione": lambda conn, p: get_summary(conn, p["range"]),
    },
    "liquidita": {
        "descrizione": (
            "Liquidità sui conti bancari: saldo totale in EUR, ripartizione per "
            "valuta e per banca, cash flow mensile, categorie di spesa, movimenti recenti."
        ),
        "parametri": {"range": _p_range("YTD")},
        "funzione": lambda conn, p: get_liquidity(conn, p["range"]),
    },
    "dividendi": {
        "descrizione": (
            "Dividendi del broker per mese (lordo, ritenute, netto), cumulato "
            "e ripartizione per titolo."
        ),
        "parametri": {"range": _p_range("MAX")},
        "funzione": lambda conn, p: get_dividends(conn, p["range"]),
    },
    "risparmio": {
        "descrizione": (
            "Saving rate e burn rate mensili dai movimenti bancari: entrate, "
            "spese, investito, tasso di risparmio per mese."
        ),
        "parametri": {"range": _p_range("YTD")},
        "funzione": lambda conn, p: get_savings(conn, p["range"]),
    },
    "fire": {
        "descrizione": (
            "Progresso verso l'indipendenza finanziaria (FIRE): numero FIRE, "
            "percentuale raggiunta, scenari deterministici di data FI."
        ),
        "parametri": {},
        "funzione": lambda conn, p: get_fire(conn),
    },
    "montecarlo": {
        "descrizione": (
            "Simulazione Monte Carlo del patrimonio: percentili a 20 anni, "
            "orizzonti e probabilità di raggiungere il numero FIRE."
        ),
        "parametri": {},
        "funzione": lambda conn, p: get_montecarlo(conn),
    },
    "spese_per_categoria": {
        "descrizione": (
            "Spese bancarie aggregate per categoria in un intervallo di date "
            "(quanto ho speso in X tra due date)."
        ),
        "parametri": {
            "da": _p_data("data di inizio dell'intervallo"),
            "a": _p_data("data di fine dell'intervallo"),
        },
        "funzione": lambda conn, p: spese_per_categoria(conn, p["da"], p["a"]),
    },
    "top_controparti": {
        "descrizione": (
            "Le controparti a cui ho pagato di più in un intervallo di date "
            "(somma delle uscite bancarie per controparte)."
        ),
        "parametri": {
            "da": _p_data("data di inizio dell'intervallo"),
            "a": _p_data("data di fine dell'intervallo"),
            "n": _p_intero(10, "quante controparti restituire"),
        },
        "funzione": lambda conn, p: top_controparti(conn, p["da"], p["a"], p["n"]),
    },
    "movimenti": {
        "descrizione": (
            "Elenco dei singoli movimenti in un intervallo di date, con filtro "
            "opzionale di testo su controparte o descrizione."
        ),
        "parametri": {
            "da": _p_data("data di inizio dell'intervallo"),
            "a": _p_data("data di fine dell'intervallo"),
            "testo": _p_testo("testo da cercare in controparte/descrizione (opzionale)"),
            "n": _p_intero(20, "numero massimo di movimenti"),
        },
        "funzione": lambda conn, p: movimenti(conn, p["da"], p["a"], p["testo"], p["n"]),
    },
    "interroga": {
        "descrizione": (
            "Interroga liberamente i MOVIMENTI per domande di ranking, superlativo o "
            "aggregazione arbitraria che gli altri strumenti non coprono. Esempi: «la "
            "spesa più grande», «i 5 bonifici più alti a giugno», «quanto ho speso per "
            "categoria quest'anno», «le 10 uscite maggiori verso Amazon». Preferiscilo "
            "SEMPRE quando la domanda chiede il massimo/minimo/«più grande»/una classifica "
            "per importo. Restituisce righe singole (senza aggregazione) o aggregati."
        ),
        "parametri": {"intento": {"tipo": "intento", "schema": _SCHEMA_INTENTO, "obbligatorio": True}},
        "funzione": lambda conn, p: _dsl_interroga(conn, p["intento"]),
    },
}


def catalogo_per_prompt() -> dict[str, Any]:
    """Il catalogo SENZA le funzioni: solo ciò che l'LLM deve conoscere."""
    return {
        nome: {"descrizione": voce["descrizione"], "parametri": voce["parametri"]}
        for nome, voce in CATALOGO.items()
    }


# ---------------------------------------------------------------------------
# Validazione dei parametri (il confine tra LLM e DB)
# ---------------------------------------------------------------------------

def _valida_valore(nome: str, pname: str, pspec: dict[str, Any], valore: Any) -> Any:
    """Valida e normalizza UN valore secondo la spec del catalogo."""
    tipo = pspec["tipo"]
    if tipo == "range":
        candidato = str(valore).strip().upper()
        candidato = _RANGE_ALIAS.get(candidato, candidato)
        if candidato not in _RANGE_VALIDI:
            raise ErroreRouting(
                f"range non valido per '{nome}': '{valore}' "
                f"(ammessi: {sorted(_RANGE_VALIDI)})"
            )
        return candidato
    if tipo == "data":
        if isinstance(valore, date):
            return valore
        try:
            return date.fromisoformat(str(valore).strip())
        except ValueError as exc:
            raise ErroreRouting(
                f"data non valida per '{nome}.{pname}': '{valore}' "
                "(formato atteso: AAAA-MM-GG)"
            ) from exc
    if tipo == "intero":
        if isinstance(valore, bool) or not str(valore).strip().lstrip("-").isdigit():
            raise ErroreRouting(
                f"valore non intero per '{nome}.{pname}': '{valore}'"
            )
        intero = int(str(valore).strip())
        if not (pspec["min"] <= intero <= pspec["max"]):
            raise ErroreRouting(
                f"'{nome}.{pname}' fuori dominio: {intero} "
                f"(ammesso: {pspec['min']}..{pspec['max']})"
            )
        return intero
    if tipo == "testo":
        testo = str(valore).strip()
        return testo or None
    if tipo == "intento":
        # Parametro strutturato dello strumento `interroga`: delega la validazione
        # (whitelist, normalizzazione) al DSL, che solleva lo stesso ErroreRouting.
        return valida_intento(valore)
    raise ErroreRouting(f"tipo di parametro sconosciuto nel catalogo: '{tipo}'")


def valida_parametri(nome: str, parametri: Any) -> dict[str, Any]:
    """Valida nome strumento e parametri: strumento ignoto, parametri non
    previsti, tipi sbagliati o date invertite → ErroreRouting (errore pulito,
    NIENTE esecuzione). Ritorna i parametri con default riempiti e tipi nativi."""
    if nome not in CATALOGO:
        raise ErroreRouting(
            f"strumento sconosciuto: '{nome}' (disponibili: {sorted(CATALOGO)})"
        )
    if not isinstance(parametri, dict):
        raise ErroreRouting(f"'parametri' non è un oggetto JSON: {parametri!r}")

    spec = CATALOGO[nome]["parametri"]
    sconosciuti = sorted(set(parametri) - set(spec))
    if sconosciuti:
        raise ErroreRouting(
            f"parametri sconosciuti per '{nome}': {sconosciuti} "
            f"(previsti: {sorted(spec)})"
        )

    validati: dict[str, Any] = {}
    for pname, pspec in spec.items():
        if pname in parametri and parametri[pname] is not None:
            validati[pname] = _valida_valore(nome, pname, pspec, parametri[pname])
        elif pspec.get("obbligatorio"):
            raise ErroreRouting(
                f"parametro obbligatorio mancante per '{nome}': '{pname}'"
            )
        else:
            validati[pname] = pspec.get("default")

    if (
        isinstance(validati.get("da"), date)
        and isinstance(validati.get("a"), date)
        and validati["da"] > validati["a"]
    ):
        raise ErroreRouting(
            f"intervallo di date invertito: 'da' ({validati['da']}) è successivo "
            f"ad 'a' ({validati['a']})"
        )
    return validati


# ---------------------------------------------------------------------------
# Stadio 1: routing
# ---------------------------------------------------------------------------

def categorie_per_prompt() -> str:
    """The categories as the database stores them (Italian) and, where it differs, the name the
    person sees on screen in the language in use."""
    nomi = {c: category_name(c) for c in CATEGORIE}
    if all(c == nome for c, nome in nomi.items()):
        return "Categorie: " + json.dumps(list(nomi), ensure_ascii=False) + "."
    return ("Categorie, nome registrato: nome che l'utente vede: "
            + json.dumps(nomi, ensure_ascii=False) + ".")


def prompt_stadio1() -> str:
    """Prompt di sistema del routing: il catalogo + il contratto JSON."""
    catalogo = json.dumps(
        catalogo_per_prompt(), ensure_ascii=False, indent=2, default=str
    )
    return (
        "Sei il router di una chat sui dati finanziari personali dell'utente. "
        "Hai a disposizione SOLO questi strumenti (nome, descrizione, parametri "
        "con tipo e default):\n"
        f"{catalogo}\n\n"
        f"Oggi è {clock.today().isoformat()}. Traduci le date relative "
        "('quest'anno', 'a giugno', 'ultimi 3 mesi') in date esplicite AAAA-MM-GG.\n"
        "Scegli LO strumento (uno solo) e i parametri per rispondere alla "
        "domanda dell'utente. Rispondi SOLO con un oggetto JSON, nessun testo "
        'fuori dal JSON:\n{"strumento": "<nome>", "parametri": {...}}\n'
        "Ometti i parametri che vuoi lasciare al valore di default. "
        "Le date vanno scritte come AAAA-MM-GG.\n"
        "Nei filtri sul campo categoria usa il nome registrato. "
        f"{categorie_per_prompt()}\n"
        "Se NESSUNO strumento può rispondere alla domanda, rispondi: "
        '{"strumento": "nessuno", "motivo": "<spiegazione breve>"}, con il motivo '
        f"scritto in {lingua_risposta()}.\n"
        "Non inventare strumenti né parametri non elencati."
    )


def instrada(
    motore: MotoreTesto, domanda: str, override: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Stadio 1: chiede al motore lo strumento, VALIDA nome e parametri.

    `override` (dalla CLI: --range/--da/--a) vince sui parametri proposti dal
    motore quando lo strumento li prevede; gli altri finiscono in `ignorati`.

    Ritorna {"strumento", "parametri" (validati), "ignorati"} oppure
    {"strumento": "nessuno", "motivo": ...}. Solleva ErroreRouting su qualunque
    risposta fuori contratto (errore pulito: non si esegue nulla).
    """
    try:
        risposta = genera_json(motore, prompt_stadio1(), domanda)
    except RuntimeError as exc:
        raise ErroreRouting(f"stadio 1 (routing) fallito: {exc}") from exc

    if not isinstance(risposta, dict) or not risposta.get("strumento"):
        raise ErroreRouting(
            f"risposta di routing senza campo 'strumento': {str(risposta)[:160]!r}"
        )

    nome = str(risposta["strumento"]).strip()
    if nome == "nessuno":
        motivo = str(
            risposta.get("motivo") or "nessuno strumento adatto alla domanda"
        )
        return {"strumento": "nessuno", "motivo": motivo}

    grezzi = risposta.get("parametri") or {}
    if not isinstance(grezzi, dict):
        raise ErroreRouting(f"'parametri' non è un oggetto JSON: {grezzi!r}")

    ignorati: list[str] = []
    if override:
        spec = CATALOGO.get(nome, {}).get("parametri", {})
        for chiave, valore in override.items():
            if chiave in spec:
                grezzi[chiave] = valore
            else:
                ignorati.append(chiave)

    return {
        "strumento": nome,
        "parametri": valida_parametri(nome, grezzi),
        "ignorati": ignorati,
    }


# ---------------------------------------------------------------------------
# Esecuzione (i numeri vengono SOLO da qui) e stadio 2 (spiegazione)
# ---------------------------------------------------------------------------

def esegui(conn: Any, nome: str, parametri: dict[str, Any]) -> dict[str, Any]:
    """Esegue lo strumento del catalogo sul DB (read-only)."""
    if nome not in CATALOGO:
        raise ErroreRouting(
            f"strumento sconosciuto: '{nome}' (disponibili: {sorted(CATALOGO)})"
        )
    funzione: Callable[[Any, dict[str, Any]], dict[str, Any]] = CATALOGO[nome]["funzione"]
    return funzione(conn, parametri)


_LINGUE_RISPOSTA = {"it": "italiano", "en": "inglese"}


def lingua_risposta() -> str:
    """The language the answers are written in: the one of the application (APP_LANGUAGE), so
    that the chat answers in the language the dashboard speaks. English when it has no name here."""
    return _LINGUE_RISPOSTA.get(current_language(), "inglese")


def prompt_stadio2(lingua: str | None = None) -> str:
    return (
        "Sei l'assistente di una dashboard finanziaria personale. Spiega in "
        f"{lingua or lingua_risposta()}, in 2-5 frasi, il risultato per l'utente (investitore retail).\n"
        "REGOLE FERME (anti-allucinazione):\n"
        "- cita SOLO numeri presenti nel JSON del risultato, senza calcolarne di "
        "nuovi (niente somme, medie o percentuali derivate);\n"
        "- se il dato chiesto non è nel JSON, dillo onestamente;\n"
        "- chiama le categorie con il nome che l'utente vede. "
        f"{categorie_per_prompt()}\n"
        "- niente consigli di investimento, niente formattazione markdown."
    )


PROMPT_STADIO2 = prompt_stadio2("italiano")


def spiega(
    motore: MotoreTesto, domanda: str, nome: str, risultato: dict[str, Any]
) -> str | None:
    """Stadio 2, FAIL-SOFT: qualunque errore del motore → None (il chiamante
    ha già i dati JSON: la prosa è un di più, mai un requisito)."""
    try:
        messaggio = (
            f"Domanda dell'utente: {domanda}\n\n"
            f"Strumento usato: {nome}\n"
            "Risultato (JSON, UNICA fonte ammessa dei numeri):\n"
            + json.dumps(_sanifica(risultato), ensure_ascii=False, indent=2)
        )
        testo = motore.genera(prompt_stadio2(), messaggio).strip()
        return testo or None
    except Exception:
        return None


def rispondi(
    motore: MotoreTesto,
    conn: Any,
    domanda: str,
    solo_dati: bool = False,
    override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pipeline completa: routing → esecuzione DB → spiegazione (fail-soft).

    Ritorna {"strumento", "parametri", "ignorati", "risultato", "spiegazione"}
    oppure {"strumento": "nessuno", "motivo": ...}. Solleva ErroreRouting sul
    routing e propaga gli errori di esecuzione (li mappa la CLI)."""
    scelta = instrada(motore, domanda, override=override)
    if scelta["strumento"] == "nessuno":
        return scelta

    risultato = esegui(conn, scelta["strumento"], scelta["parametri"])
    spiegazione = (
        None if solo_dati
        else spiega(motore, domanda, scelta["strumento"], risultato)
    )
    return {
        "strumento": scelta["strumento"],
        "parametri": _sanifica(scelta["parametri"]),
        "ignorati": scelta["ignorati"],
        "risultato": _sanifica(risultato),
        "spiegazione": spiegazione,
    }


def eventi(
    motore: MotoreTesto,
    conn: Any,
    domanda: str,
    override: dict[str, Any] | None = None,
):
    """Come `rispondi`, ma a STADI per lo streaming SSE: `yield` di
    (evento, payload) man mano che la pipeline avanza. NON solleva mai —
    gli errori diventano eventi `("errore", {...})` — e chiude SEMPRE con
    `("fine", {})` (i frame SSE partono col primo yield: dopo non si può
    più cambiare stato HTTP, quindi qui gli errori sono dati, non eccezioni).

    Sequenze possibili:
      instradato → dati → spiegazione → fine   (felice; spiegazione può essere None)
      instradato(nessuno) → fine               (nessuno strumento adatto)
      errore(routing) → fine                   (stadio 1 fuori contratto)
      instradato → errore(db) → fine           (esecuzione fallita)
    """
    try:
        scelta = instrada(motore, domanda, override=override)
    except ErroreRouting as exc:
        yield ("errore", {"tipo": "routing", "messaggio": str(exc)})
        yield ("fine", {})
        return

    if scelta["strumento"] == "nessuno":
        yield ("instradato", {
            "strumento": "nessuno",
            "motivo": scelta.get("motivo", ""),
        })
        yield ("fine", {})
        return

    yield ("instradato", {
        "strumento": scelta["strumento"],
        "parametri": _sanifica(scelta["parametri"]),
        "ignorati": scelta["ignorati"],
    })

    try:
        risultato = esegui(conn, scelta["strumento"], scelta["parametri"])
    except Exception as exc:  # DB giù, tool fallito: errore pulito, non crash
        yield ("errore", {"tipo": "db", "messaggio": str(exc)})
        yield ("fine", {})
        return

    yield ("dati", {"risultato": _sanifica(risultato)})

    spiegazione = spiega(motore, domanda, scelta["strumento"], risultato)
    yield ("spiegazione", {"spiegazione": spiegazione})
    yield ("fine", {})


# ---------------------------------------------------------------------------
# CLI: python -m ai.chat "domanda" [--json] [--range] [--da] [--a]
# ---------------------------------------------------------------------------

def _log(messaggio: str) -> None:
    print(f"[chat] {messaggio}", flush=True)


def _log_errore(messaggio: str) -> None:
    print(f"[chat] ERRORE: {messaggio}", file=sys.stderr, flush=True)


def _apri_connessione():
    """Connessione Postgres READ-ONLY (la chat non scrive mai sul DB).
    Credenziali SOLO da variabili d'ambiente / .env git-ignored —
    stesso pattern di report/run.py."""
    import psycopg

    from analytics import monthly_report

    conninfo = monthly_report._pg_conninfo()
    conn = psycopg.connect(**conninfo)
    conn.read_only = True  # cintura di sicurezza: la sessione non può scrivere
    return conn


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ai.chat",
        description=(
            "Chat coi propri dati finanziari (v1 CLI): l'LLM sceglie lo "
            "strumento, i numeri li calcola il database (read-only), l'LLM "
            "li spiega. Niente numeri inventati."
        ),
    )
    parser.add_argument("domanda", help="Domanda in linguaggio naturale sui propri dati.")
    parser.add_argument(
        "--json", action="store_true", dest="solo_dati",
        help="Stampa solo i dati (salta la spiegazione AI).",
    )
    parser.add_argument("--range", help="Override della finestra (1M|6M|YTD|1A|MAX).")
    parser.add_argument("--da", help="Override della data di inizio (AAAA-MM-GG).")
    parser.add_argument("--a", help="Override della data di fine (AAAA-MM-GG).")
    args = parser.parse_args(argv)

    domanda = args.domanda.strip()
    if not domanda:
        _log_errore("domanda vuota.")
        return 2

    # .env per credenziali DB e provider del motore (mai nel codice).
    from analytics import monthly_report
    monthly_report._load_dotenv()

    # Motore LLM: senza motore la chat non esiste (fail-loud, diverso dal
    # report mensile dove il commento è opzionale).
    try:
        motore = crea_motore_testo()
    except Exception as exc:
        _log_errore(f"motore LLM non configurabile: {exc}")
        return 2
    if motore is None:
        _log_errore(
            "nessun motore LLM configurato (AI_LLM_PROVIDER=none/assente): "
            "la chat richiede un motore."
        )
        return 2

    override = {
        k: v for k, v in (("range", args.range), ("da", args.da), ("a", args.a)) if v
    }

    # [stadio 1] Routing: fail-loud su risposta fuori contratto.
    try:
        scelta = instrada(motore, domanda, override=override)
    except ErroreRouting as exc:
        _log_errore(f"routing: {exc}")
        return 3

    if scelta["strumento"] == "nessuno":
        _log(f"nessuno strumento adatto alla domanda: {scelta['motivo']}")
        return 0

    for chiave in scelta["ignorati"]:
        _log(
            f"nota: override --{chiave} ignorato "
            f"(lo strumento '{scelta['strumento']}' non lo prevede)."
        )

    # Trasparenza: si dichiara COSA si sta per eseguire, prima di eseguirlo.
    _log(f"strumento: {scelta['strumento']}")
    _log("parametri: " + json.dumps(
        _sanifica(scelta["parametri"]), ensure_ascii=False, default=str
    ))

    # [esecuzione] I numeri vengono SOLO dal DB (read-only).
    try:
        with _apri_connessione() as conn:
            risultato = esegui(conn, scelta["strumento"], scelta["parametri"])
    except RuntimeError as exc:  # configurazione (env POSTGRES_* mancanti)
        _log_errore(f"configurazione: {exc}")
        return 2
    except ValueError as exc:  # dominio dati (es. servono 2 snapshot NAV)
        _log_errore(f"esecuzione: {exc}")
        return 4
    except Exception as exc:  # DB giù/irraggiungibile: fallire in modo pulito
        _log_errore(f"DB/esecuzione: {exc}")
        return 4

    # I dati PRIMA della prosa: il JSON esce sempre, comunque vada lo stadio 2.
    print(json.dumps(_sanifica(risultato), ensure_ascii=False, indent=2))

    if args.solo_dati:
        return 0

    # [stadio 2] Spiegazione: FAIL-SOFT, i dati sopra restano la risposta.
    spiegazione = spiega(motore, domanda, scelta["strumento"], risultato)
    if spiegazione is None:
        _log("spiegazione AI non disponibile (fail-soft): valgono i dati JSON sopra.")
    else:
        print(f"\n{spiegazione}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
