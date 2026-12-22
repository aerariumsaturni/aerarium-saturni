# ai/dsl.py — DSL "interroga": un intento JSON strutturato (dall'LLM) diventa
# un SELECT parametrizzato scritto DAL NOSTRO codice. L'LLM non tocca mai SQL
# grezzo e non può uscire dalla whitelist. Opera solo su `transactions`
# (+ join `accounts` per il perimetro).
from __future__ import annotations

from datetime import date
from typing import Any, Iterable

from analytics.categorie import colonne_categoria, sql_categoria_effettiva
from api.language import stored_category
from api import queries  # _BANK_SQL_A (perimetro bancario unico, come ai/chat.py)

_BROKER_SOURCE = "ibkr"  # accounts.source dei conti broker (schema: db/schema.sql)

# `amount_base` e' nella valuta `base_currency` DELLA
# RIGA. Finche' gli strumenti della chat non ricevono `ccy` il
# compilatore aggiunge SEMPRE questo filtro: somme, medie e superlativi su basi
# miste sarebbero numeri falsi. Le righe escluse si contano e si dichiarano.
VALUTA_BASE_DSL = "EUR"
_FILTRO_BASE = f"t.base_currency = '{VALUTA_BASE_DSL}'"

_LIMITE_MIN, _LIMITE_MAX, _LIMITE_DEFAULT = 1, 100, 20

_TIPO_NUM, _TIPO_DATA, _TIPO_TESTO, _TIPO_BOOL = "num", "data", "testo", "bool"

# Colonne filtrabili (WHERE) → tipo del valore atteso.
CAMPI_FILTRO: dict[str, str] = {
    "importo": _TIPO_NUM,
    "importo_eur": _TIPO_NUM,
    "data": _TIPO_DATA,
    "valuta": _TIPO_TESTO,
    "controparte": _TIPO_TESTO,
    "descrizione": _TIPO_TESTO,
    "categoria": _TIPO_TESTO,
    "ricorrente": _TIPO_BOOL,
}
# Ordinabili in modo righe: i campi filtro + la magnitudine (risolve i superlativi).
CAMPI_ORDINE_RIGHE: set[str] = set(CAMPI_FILTRO) | {"importo_assoluto"}
# Dimensioni di raggruppamento ammesse.
CAMPI_RAGGRUPPABILI: set[str] = {"categoria", "controparte", "valuta", "ricorrente"}

OPERATORI = {"=", "!=", "<", "<=", ">", ">=", "contiene", "in"}
PERIMETRI = {"banca", "broker", "tutto"}
SEGNI = {"uscite", "entrate", "tutto"}
METRICHE = {"somma", "conteggio", "media"}
VERSI = {"asc", "desc"}


class ErroreRouting(ValueError):
    """Intento/routing fuori contratto: errore PULITO, niente esecuzione.
    Definito qui (layer basso); `ai/chat.py` lo re-importa per compatibilità."""


# --- helper di validazione -------------------------------------------------

def _valida_data(valore: Any, dove: str) -> date:
    if isinstance(valore, date):
        return valore
    try:
        return date.fromisoformat(str(valore).strip())
    except ValueError as exc:
        raise ErroreRouting(f"data non valida in {dove}: {valore!r} (atteso AAAA-MM-GG)") from exc


def _valida_numero(valore: Any, dove: str) -> float:
    if isinstance(valore, bool):
        raise ErroreRouting(f"valore numerico non valido in {dove}: {valore!r}")
    try:
        return float(valore)
    except (TypeError, ValueError) as exc:
        raise ErroreRouting(f"valore numerico non valido in {dove}: {valore!r}") from exc


def _valida_bool(valore: Any, dove: str) -> bool:
    if isinstance(valore, bool):
        return valore
    s = str(valore).strip().lower()
    if s in ("true", "1", "si", "sì", "vero"):
        return True
    if s in ("false", "0", "no", "falso"):
        return False
    raise ErroreRouting(f"valore booleano non valido in {dove}: {valore!r}")


def _valida_valore_campo(campo: str, valore: Any, dove: str) -> Any:
    tipo = CAMPI_FILTRO[campo]
    if tipo == _TIPO_DATA:
        return _valida_data(valore, dove)
    if tipo == _TIPO_NUM:
        return _valida_numero(valore, dove)
    if tipo == _TIPO_BOOL:
        return _valida_bool(valore, dove)
    # the person writes the name on screen, the database holds the Italian one
    return stored_category(str(valore)) if campo == "categoria" else str(valore)


def _valida_filtro(filtro: Any) -> dict[str, Any]:
    if not isinstance(filtro, dict):
        raise ErroreRouting(f"filtro non è un oggetto JSON: {filtro!r}")
    campo, op = filtro.get("campo"), filtro.get("op")
    if campo not in CAMPI_FILTRO:
        raise ErroreRouting(
            f"campo di filtro sconosciuto: {campo!r} (ammessi: {sorted(CAMPI_FILTRO)})"
        )
    if op not in OPERATORI:
        raise ErroreRouting(f"operatore sconosciuto: {op!r} (ammessi: {sorted(OPERATORI)})")
    if "valore" not in filtro:
        raise ErroreRouting(f"filtro senza 'valore': {filtro!r}")
    valore = filtro["valore"]
    dove = f"filtro {campo} {op}"
    if op == "in":
        if not isinstance(valore, list) or not valore:
            raise ErroreRouting(f"l'operatore 'in' richiede una lista non vuota in {dove}")
        valore = [_valida_valore_campo(campo, v, dove) for v in valore]
    elif op == "contiene":
        if CAMPI_FILTRO[campo] != _TIPO_TESTO:
            raise ErroreRouting(f"'contiene' vale solo sui campi testo, non su {campo!r}")
        valore = _valida_valore_campo(campo, valore, dove)
    else:
        valore = _valida_valore_campo(campo, valore, dove)
    return {"campo": campo, "op": op, "valore": valore}


def valida_intento(intento: Any) -> dict[str, Any]:
    """Valida e normalizza un intento. Solleva ErroreRouting su qualunque
    violazione della whitelist (niente esecuzione). Non tocca il DB."""
    if not isinstance(intento, dict):
        raise ErroreRouting(f"'intento' non è un oggetto JSON: {intento!r}")
    ammesse = {"perimetro", "segno", "periodo", "filtri", "aggregazione", "ordina", "limite"}
    ignote = sorted(set(intento) - ammesse)
    if ignote:
        raise ErroreRouting(f"chiavi di intento sconosciute: {ignote} (ammesse: {sorted(ammesse)})")

    perimetro = intento.get("perimetro", "tutto")
    if perimetro not in PERIMETRI:
        raise ErroreRouting(f"perimetro non valido: {perimetro!r} (ammessi: {sorted(PERIMETRI)})")
    segno = intento.get("segno", "tutto")
    if segno not in SEGNI:
        raise ErroreRouting(f"segno non valido: {segno!r} (ammessi: {sorted(SEGNI)})")

    da = a = None
    periodo_in = intento.get("periodo")
    if periodo_in is not None:
        if not isinstance(periodo_in, dict):
            raise ErroreRouting(f"'periodo' non è un oggetto: {periodo_in!r}")
        extra = sorted(set(periodo_in) - {"da", "a"})
        if extra:
            raise ErroreRouting(f"chiavi di periodo sconosciute: {extra} (ammesse: da, a)")
        if periodo_in.get("da") is not None:
            da = _valida_data(periodo_in["da"], "periodo.da")
        if periodo_in.get("a") is not None:
            a = _valida_data(periodo_in["a"], "periodo.a")
        if da and a and da > a:
            raise ErroreRouting(f"periodo invertito: da {da} è dopo a {a}")

    filtri_in = intento.get("filtri", [])
    if not isinstance(filtri_in, list):
        raise ErroreRouting(f"'filtri' non è una lista: {filtri_in!r}")
    filtri = [_valida_filtro(f) for f in filtri_in]

    aggregazione = None
    aggr_in = intento.get("aggregazione")
    if aggr_in is not None:
        if not isinstance(aggr_in, dict):
            raise ErroreRouting(f"'aggregazione' non è un oggetto: {aggr_in!r}")
        metrica, per = aggr_in.get("metrica"), aggr_in.get("per")
        if metrica not in METRICHE:
            raise ErroreRouting(f"metrica non valida: {metrica!r} (ammesse: {sorted(METRICHE)})")
        if per not in CAMPI_RAGGRUPPABILI:
            raise ErroreRouting(
                f"'per' non raggruppabile: {per!r} (ammessi: {sorted(CAMPI_RAGGRUPPABILI)})"
            )
        aggregazione = {"metrica": metrica, "per": per}

    ord_in = intento.get("ordina")
    if ord_in is not None:
        if not isinstance(ord_in, dict):
            raise ErroreRouting(f"'ordina' non è un oggetto: {ord_in!r}")
        campo = ord_in.get("campo")
        verso = ord_in.get("verso", "desc")
        if verso not in VERSI:
            raise ErroreRouting(f"verso di ordinamento non valido: {verso!r} (ammessi: asc, desc)")
        if aggregazione is None:
            if campo not in CAMPI_ORDINE_RIGHE:
                raise ErroreRouting(
                    f"campo di ordinamento non valido (modo righe): {campo!r} "
                    f"(ammessi: {sorted(CAMPI_ORDINE_RIGHE)})"
                )
        else:
            ammessi = {"valore", aggregazione["per"]}
            if campo not in ammessi:
                raise ErroreRouting(
                    f"campo di ordinamento non valido (modo aggregato): {campo!r} "
                    f"(ammessi: {sorted(ammessi)})"
                )
        ordina = {"campo": campo, "verso": verso}
    else:
        ordina = ({"campo": "valore", "verso": "desc"} if aggregazione
                  else {"campo": "data", "verso": "desc"})

    limite_in = intento.get("limite", _LIMITE_DEFAULT)
    if isinstance(limite_in, bool) or not isinstance(limite_in, int):
        try:
            limite_in = int(str(limite_in).strip())
        except (TypeError, ValueError) as exc:
            raise ErroreRouting(f"'limite' non è un intero: {limite_in!r}") from exc
    if not (_LIMITE_MIN <= limite_in <= _LIMITE_MAX):
        raise ErroreRouting(
            f"'limite' fuori dominio: {limite_in} (ammesso {_LIMITE_MIN}..{_LIMITE_MAX})"
        )

    return {
        "perimetro": perimetro, "segno": segno,
        "periodo": {"da": da, "a": a}, "filtri": filtri,
        "aggregazione": aggregazione, "ordina": ordina, "limite": limite_in,
    }


# --- compilazione: intento validato → SELECT parametrizzato -----------------

def _espr_campo(campo: str, colonne_cat: Iterable[str] = ()) -> str:
    """Espressione SQL per un campo DSL (whitelist: nessun input libero qui).
    Difesa in profondità: un campo fuori mappa → ErroreRouting pulito (non un
    KeyError nudo), così la whitelist resta robusta anche a estensioni future."""
    if campo == "categoria":
        # categoria effettiva: precedenza SOLO in analytics/categorie.py
        return sql_categoria_effettiva(colonne_cat, "t", fallback_tecnica=True)
    espr = {
        "importo": "t.amount",
        "importo_eur": "t.amount_base",   # nella base di riga: filtrata a EUR
        "importo_assoluto": "ABS(t.amount_base)",
        "data": "t.date",
        "valuta": "t.currency",
        "controparte": "t.counterparty",
        "descrizione": "t.description",
        "ricorrente": "t.is_recurring",
    }.get(campo)
    if espr is None:
        raise ErroreRouting(f"campo non in whitelist: {campo!r}")
    return espr


def _usa_eur(intento: dict[str, Any]) -> bool:
    """True se l'operazione poggia su amount_base → i NULL vanno esclusi."""
    aggr = intento["aggregazione"]
    if aggr is not None:
        return aggr["metrica"] in ("somma", "media")
    return intento["ordina"]["campo"] in ("importo_eur", "importo_assoluto")


def _base_where(intento: dict[str, Any], ph: str, e_sqlite: bool,
                colonne_cat: Iterable[str] = ()):
    """Clausole WHERE comuni (perimetro, segno, periodo, filtri) + params.
    Ritorna (clausole:list[str], params:list). Le date sono inline; il resto param."""
    clausole: list[str] = []
    params: list[Any] = []
    perimetro = intento["perimetro"]
    if perimetro == "banca":
        clausole.append(queries._BANK_SQL_A)
    elif perimetro == "broker":
        clausole.append(f"a.source = '{_BROKER_SOURCE}'")
    segno = intento["segno"]
    if segno == "uscite":
        clausole.append("t.amount < 0")
    elif segno == "entrate":
        clausole.append("t.amount > 0")
    da, a = intento["periodo"]["da"], intento["periodo"]["a"]
    if da:
        clausole.append(f"t.date >= '{da.isoformat()}'")
    if a:
        clausole.append(f"t.date <= '{a.isoformat()}'")
    like = "LIKE" if e_sqlite else "ILIKE"
    for f in intento["filtri"]:
        espr, op, val = _espr_campo(f["campo"], colonne_cat), f["op"], f["valore"]
        e_data = CAMPI_FILTRO[f["campo"]] == _TIPO_DATA
        if op == "in":
            if e_data:
                clausole.append(f"{espr} IN ({', '.join(chr(39) + v.isoformat() + chr(39) for v in val)})")
            else:
                clausole.append(f"{espr} IN ({', '.join([ph] * len(val))})")
                params.extend(val)
        elif op == "contiene":
            clausole.append(f"{espr} {like} {ph}")
            params.append(f"%{val}%")
        elif e_data:
            clausole.append(f"{espr} {op} '{val.isoformat()}'")
        else:
            clausole.append(f"{espr} {op} {ph}")
            params.append(val)
    return clausole, params


def compila_sql(intento: dict[str, Any], e_sqlite: bool,
                colonne_cat: Iterable[str] = ()) -> dict[str, Any]:
    """Intento VALIDATO → dict con il SELECT principale, i params, la query di
    conteggio dei movimenti esclusi per amount_base NULL (se serve) e quella dei
    movimenti esclusi perche' a base diversa da VALUTA_BASE_DSL (sempre)."""
    ph = "?" if e_sqlite else "%s"
    base, params = _base_where(intento, ph, e_sqlite, colonne_cat)
    join = "" if intento["perimetro"] == "tutto" else " JOIN accounts a ON a.id = t.account_id"
    usa_eur = _usa_eur(intento)
    where_princ = (list(base) + [_FILTRO_BASE]
                   + (["t.amount_base IS NOT NULL"] if usa_eur else []))
    clausola = " WHERE " + " AND ".join(where_princ)
    limite = intento["limite"]
    verso = intento["ordina"]["verso"]

    # Conteggio degli esclusi (solo quando si poggia su EUR): stesso filtro base
    # ma amount_base NULL. Riusa `base` (niente duplicazione dei predicati).
    esclusi_sql = esclusi_params = None
    if usa_eur:
        we = list(base) + [_FILTRO_BASE, "t.amount_base IS NULL"]
        esclusi_sql = f"SELECT COUNT(*) FROM transactions t{join} WHERE " + " AND ".join(we)
        esclusi_params = list(params)
    # righe tolte dal filtro sulla valuta base (dichiarate sempre)
    wb = list(base) + [f"t.base_currency <> '{VALUTA_BASE_DSL}'"]
    esclusi_base_sql = f"SELECT COUNT(*) FROM transactions t{join} WHERE " + " AND ".join(wb)
    esclusi_base_params = list(params)

    if intento["aggregazione"] is None:
        cat = _espr_campo("categoria", colonne_cat)
        cols = (f"t.id, t.date, t.amount, t.currency, t.amount_base, "
                f"t.counterparty, t.description, {cat} AS categoria")
        ord_espr = _espr_campo(intento["ordina"]["campo"], colonne_cat)
        sql = (f"SELECT {cols} FROM transactions t{join}{clausola} "
               f"ORDER BY {ord_espr} {verso}, t.id DESC LIMIT {limite}")
        return {"modo": "righe", "sql": sql, "params": params,
                "esclusi_sql": esclusi_sql, "esclusi_params": esclusi_params,
                "esclusi_base_sql": esclusi_base_sql,
                "esclusi_base_params": esclusi_base_params}

    aggr = intento["aggregazione"]
    per_espr = _espr_campo(aggr["per"], colonne_cat)
    misura = "-t.amount_base" if intento["segno"] == "uscite" else "t.amount_base"
    metrica_sql = {"somma": f"SUM({misura})", "media": f"AVG({misura})",
                   "conteggio": "COUNT(*)"}[aggr["metrica"]]
    ord_target = "valore" if intento["ordina"]["campo"] == "valore" else "chiave"
    sql = (f"SELECT {per_espr} AS chiave, {metrica_sql} AS valore, COUNT(*) AS movimenti "
           f"FROM transactions t{join}{clausola} GROUP BY {per_espr} "
           f"ORDER BY {ord_target} {verso} LIMIT {limite}")
    return {"modo": "aggregato", "sql": sql, "params": params,
            "esclusi_sql": esclusi_sql, "esclusi_params": esclusi_params,
            "esclusi_base_sql": esclusi_base_sql,
            "esclusi_base_params": esclusi_base_params}


# --- esecuzione (read-only): i numeri vengono SOLO da qui -------------------

def _e_sqlite(conn: Any) -> bool:
    return type(conn).__module__.split(".")[0] == "sqlite3"



def interroga(conn: Any, intento: dict[str, Any]) -> dict[str, Any]:
    """Valida (difesa in profondità), compila ed esegue l'intento sul DB
    read-only. Ritorna righe o aggregati + l'SQL compilato (trasparenza)."""
    intento = valida_intento(intento)
    e_sqlite = _e_sqlite(conn)
    piano = compila_sql(intento, e_sqlite=e_sqlite, colonne_cat=colonne_categoria(conn))

    esclusi = 0
    if piano["esclusi_sql"] is not None:
        cur = conn.cursor()
        cur.execute(piano["esclusi_sql"], piano["esclusi_params"])
        esclusi = int(cur.fetchone()[0])

    cur = conn.cursor()
    cur.execute(piano["esclusi_base_sql"], piano["esclusi_base_params"])
    esclusi_base = int(cur.fetchone()[0])

    cur = conn.cursor()
    cur.execute(piano["sql"], piano["params"])
    comune = {
        "perimetro": intento["perimetro"], "segno": intento["segno"],
        "da": intento["periodo"]["da"].isoformat() if intento["periodo"]["da"] else None,
        "a": intento["periodo"]["a"].isoformat() if intento["periodo"]["a"] else None,
        "esclusi_senza_eur": esclusi, "sql": piano["sql"],
        # solo righe a base EUR; quante ne sono rimaste fuori
        "valuta_base": VALUTA_BASE_DSL, "esclusi_base_non_eur": esclusi_base,
    }

    if piano["modo"] == "righe":
        movimenti = [
            {"id": r[0], "data": queries._to_date(r[1]).isoformat(),
             "importo": float(r[2]), "valuta": r[3],
             "importo_eur": (float(r[4]) if r[4] is not None else None),
             "controparte": r[5], "descrizione": r[6], "categoria": r[7]}
            for r in cur.fetchall()
        ]
        return {"modo": "righe", **comune, "movimenti": movimenti,
                "ordinato_per": intento["ordina"], "n_max": intento["limite"]}

    gruppi = [
        # Dimensione di raggruppamento NULL (categoria/controparte assente) →
        # etichetta leggibile invece di None (coerenza coi tool dedicati).
        {"chiave": (r[0] if r[0] is not None else "(non specificato)"),
         "valore": (float(r[1]) if r[1] is not None else None),
         "movimenti": int(r[2])}
        for r in cur.fetchall()
    ]
    totale = None
    if intento["aggregazione"]["metrica"] == "somma":
        totale = sum(g["valore"] for g in gruppi if g["valore"] is not None)
    return {"modo": "aggregato", **comune, "gruppi": gruppi,
            "metrica": intento["aggregazione"]["metrica"],
            "per": intento["aggregazione"]["per"], "totale": totale}
