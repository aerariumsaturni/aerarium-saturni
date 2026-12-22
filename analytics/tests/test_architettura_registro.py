"""Test di ARCHITETTURA del registro nativo-prima.

Rete di sicurezza grep-based sui sorgenti di produzione (non sui test):

  (A) `net_worth_snapshots` si legge SOLO nei moduli autorizzati: il caricatore unico
      `analytics/valuta.py` (che sceglie una riga per data PRIMA di ogni somma) e le
      implementazioni dichiarate qui sotto, ciascuna con il suo motivo. Chiunque
      aggiunga una `SELECT … FROM net_worth_snapshots` altrove rischia di contare due
      volte le date con due serie (EUR e CHF): il test diventa rosso.
  (B) ogni `SUM(<…>_base)` in SQL filtra o raggruppa per `base_currency` nella stessa
      istruzione: una somma di basi miste e' un numero falso.
  (C) ogni file che legge una colonna `*_base` legge anche la sua `base_currency`
      (o passa da `valore_riga`): la valuta di una colonna `_base` e' un dato della
      riga, mai un'assunzione.
  (D) granularita' per ISTRUZIONE SQL:
      (C) a livello di file lascia passare una query nuova che ignora la valuta in un
      file che la nomina altrove. Qui l'unita' e' l'istruzione Python semplice che
      contiene l'SQL (assegnazione, `cur.execute(...)`, `return`: tutte le stringhe
      dell'istruzione, concatenazioni e f-string comprese) o, nei file .sql/.sh, lo
      statement fino al `;`. Se nomina una colonna `*_base` deve nominare anche
      `base_currency`. Non contano i soli test di nullita' (`x_base IS [NOT] NULL`,
      nessun valore letto) ne' le docstring.
      LIMITE DICHIARATO: e' un controllo
      testuale. Non vede un frammento SQL senza parole chiave (es. una variabile
      `"t.amount_base, "` incollata altrove: la copre solo (C)), ne' verifica che
      `base_currency` sia davvero USATA dal codice Python che legge il risultato.

Le eccezioni sono un elenco ESPLICITO e motivato. La controprova
(test che il controllo diventi rosso) e' in fondo.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]

# Cartelle di produzione scandite (codice che gira); test, migrazioni, frontend e
# documentazione sono fuori.
_CARTELLE = ("ai", "analytics", "api", "chatservice", "connectors", "dashboards",
             "jobs", "report", "scripts")
_ESTENSIONI = {".py", ".sql", ".sh"}

_LETTURA_NAV = re.compile(r"\b(?:from|join)\s+net_worth_snapshots\b", re.IGNORECASE)
_COLONNA_BASE = re.compile(r"\b(?:amount|balance|market_value|proceeds|commission)_base\b")
_SOMMA_BASE = re.compile(
    r"SUM\(\s*-?\s*(?:\w+\.)?(?:amount|balance|market_value|proceeds|commission)_base\b",
    re.IGNORECASE)

# (D) istruzione che contiene SQL; test di nullita' (nessun valore letto) esclusi
_PAROLE_SQL = re.compile(r"\b(?:select|from|join|where|update|insert)\b", re.IGNORECASE)
_SOLO_NULLITA = re.compile(
    r"\b(?:\w+\.)?(?:amount|balance|market_value|proceeds|commission)_base"
    r"\s+IS\s+(?:NOT\s+)?NULL\b", re.IGNORECASE)
_ISTRUZIONI_SEMPLICI = (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr, ast.Return)

# (A) chi puo' leggere net_worth_snapshots, e perche'
AUTORIZZATI_NAV: dict[str, str] = {
    "analytics/valuta.py": "caricatore UNICO (carica_serie_nav): una riga per data",
    "analytics/check_gate_storico.py": "cancello PortfolioAnalyst: serie nativa, implementazione indipendente",
    "analytics/check_gate_valuta.py": "cancello valuta: ricalcolo indipendente, NON importa analytics/valuta.py",
    "analytics/check_gate_cassa.py": "cancello cassa: breakdown cash della sola serie di una valuta",
    "connectors/ibkr/db.py": "scrittore degli snapshot + WARNING «serie parallele» (solo valute e date, nessuna somma)",
    "analytics/realized.py": "only the last row (cash or holdings?), nothing summed or shown",
    "connectors/ibkr/realized.py": "only the first day with money (MIN of the date, no sum): which years to ask IBKR for",
    "dashboards/provision_metabase.py": "Metabase: spento di default, fuori perimetro del registro nativo-prima",
    "analytics/sql/reconcile_versato.sql": "SQL di audit manuale, filtrato sulla serie EUR",
}
# Il caricatore unico legge la tabella in UN solo punto.
LETTURE_NEL_CARICATORE = 1

# (B) e (C): eccezioni motivate
ECCEZIONI_BASE: dict[str, str] = {
    "dashboards/provision_metabase.py": "Metabase: spento di default, fuori perimetro del registro nativo-prima",
    "ai/categorize.py": "COALESCE(amount_base, amount) solo come ordine di grandezza nel prompt, mai sommato",
}
# Passi dell'onda 1 ancora da fare: si TOLGONO quando il passo e' fatto.
IN_CORSO: dict[str, str] = {}   # onda 1 completata: nessuna voce in sospeso
ECCEZIONI_BASE.update(IN_CORSO)

# i connettori SCRIVONO le colonne _base (non le sommano): fuori da (C)
_PREFISSI_SCRITTORI = ("connectors/",)


def _sorgenti() -> dict[str, str]:
    out = {}
    for cartella in _CARTELLE:
        for p in (RADICE / cartella).rglob("*"):
            if p.suffix not in _ESTENSIONI or not p.is_file():
                continue
            rel = p.relative_to(RADICE).as_posix()
            if "/tests/" in rel or "/__pycache__/" in rel:
                continue
            out[rel] = p.read_text(encoding="utf-8", errors="replace")
    return out


def istruzioni_sql_con_base(rel: str, testo: str) -> list[tuple[int, str]]:
    """(riga, testo SQL) di ogni istruzione che legge il VALORE di una colonna _base.

    .py: istruzione Python semplice (tutte le sue costanti stringa, f-string e
    concatenazioni comprese), docstring escluse. .sql/.sh: statement fino al `;`.
    """
    out: list[tuple[int, str]] = []
    if rel.endswith(".py"):
        for st in ast.walk(ast.parse(testo)):
            if not isinstance(st, _ISTRUZIONI_SEMPLICI):
                continue
            if isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant):
                continue  # docstring / stringa nuda
            sql = " ".join(n.value for n in ast.walk(st)
                           if isinstance(n, ast.Constant) and isinstance(n.value, str))
            if _PAROLE_SQL.search(sql) and _COLONNA_BASE.search(_SOLO_NULLITA.sub("", sql)):
                out.append((st.lineno, sql))
    else:
        riga = 1
        for pezzo in re.split(r"(;\s*(?:\n|$))", testo):
            if (_PAROLE_SQL.search(pezzo)
                    and _COLONNA_BASE.search(_SOLO_NULLITA.sub("", pezzo))):
                out.append((riga, pezzo))
            riga += pezzo.count("\n")
    return out


def violazioni(sorgenti: dict[str, str]) -> list[str]:
    """Elenco leggibile delle violazioni (A), (B), (C) su {percorso: testo}."""
    errori: list[str] = []
    for rel, testo in sorted(sorgenti.items()):
        letture = _LETTURA_NAV.findall(testo)
        if letture and rel not in AUTORIZZATI_NAV:
            errori.append(f"(A) {rel}: legge net_worth_snapshots fuori dai moduli autorizzati")
        if rel == "analytics/valuta.py" and len(letture) != LETTURE_NEL_CARICATORE:
            errori.append(f"(A) {rel}: {len(letture)} letture, atteso 1 (caricatore unico)")
        if rel in ECCEZIONI_BASE:
            continue
        righe = testo.splitlines()
        for i, riga in enumerate(righe):
            if _SOMMA_BASE.search(riga):
                istruzione = "\n".join(righe[max(0, i - 8): i + 12])
                if "base_currency" not in istruzione:
                    errori.append(f"(B) {rel}:{i + 1}: SUM di una colonna _base senza base_currency")
        if (not rel.startswith(_PREFISSI_SCRITTORI) and _COLONNA_BASE.search(testo)
                and "base_currency" not in testo and "valore_riga" not in testo):
            errori.append(f"(C) {rel}: legge colonne _base senza la loro base_currency")
        if not rel.startswith(_PREFISSI_SCRITTORI):
            for riga, sql in istruzioni_sql_con_base(rel, testo):
                if "base_currency" not in sql:
                    errori.append(f"(D) {rel}:{riga}: istruzione SQL su una colonna _base "
                                  "senza base_currency")
    return errori


def test_produzione_rispetta_il_registro_nativo_prima():
    assert violazioni(_sorgenti()) == []


def test_ogni_autorizzazione_esiste_ancora():
    """Un'eccezione che non serve piu' va tolta: l'elenco resta vero."""
    sorgenti = _sorgenti()
    for rel in AUTORIZZATI_NAV:
        assert rel in sorgenti, f"{rel} non esiste piu': togliere l'autorizzazione"
        assert _LETTURA_NAV.search(sorgenti[rel]), f"{rel} non legge piu' la tabella"
    for rel in ECCEZIONI_BASE:
        assert rel in sorgenti, f"{rel} non esiste piu': togliere l'eccezione"


# --- controprova: il controllo diventa ROSSO ---------------------------------------

def test_controprova_lettura_nav_non_autorizzata_e_rossa():
    sorgenti = dict(_sorgenti())
    sorgenti["api/nuovo_endpoint.py"] = (
        'cur.execute("SELECT snapshot_date, net_worth FROM net_worth_snapshots")\n'
    )
    assert any(e.startswith("(A) api/nuovo_endpoint.py") for e in violazioni(sorgenti))


def test_controprova_seconda_lettura_nel_caricatore_e_rossa():
    sorgenti = dict(_sorgenti())
    sorgenti["analytics/valuta.py"] += '\nX = "SELECT 1 FROM net_worth_snapshots"\n'
    assert any("atteso 1" in e for e in violazioni(sorgenti))


def test_controprova_somma_di_basi_miste_e_rossa():
    sorgenti = dict(_sorgenti())
    sorgenti["api/nuovo_endpoint.py"] = (
        'cur.execute("SELECT SUM(t.amount_base) FROM transactions t")\n'
        + "\n" * 40 + "# la valuta citata MOLTO lontano non basta: base_currency\n"
    )
    errori = violazioni(sorgenti)
    assert any(e.startswith("(B) api/nuovo_endpoint.py:1") for e in errori)


def test_controprova_lettura_base_senza_valuta_e_rossa():
    sorgenti = dict(_sorgenti())
    sorgenti["report/nuovo.py"] = 'cur.execute("SELECT amount_base FROM transactions")\n'
    assert "(C) report/nuovo.py: legge colonne _base senza la loro base_currency" in violazioni(sorgenti)


def test_controprova_query_nuova_senza_valuta_in_file_che_la_nomina_altrove_e_rossa():
    """Il caso della riserva 1: il file nomina gia' base_currency/valore_riga, la
    regola (C) per file passa, la (D) per istruzione no."""
    sorgenti = dict(_sorgenti())
    assert "base_currency" in sorgenti["api/queries.py"]
    sorgenti["api/queries.py"] += (
        "\n\ndef nuovo(cur):\n"
        "    cur.execute(\n"
        "        \"SELECT t.date, t.amount_base \"\n"
        "        \"FROM transactions t WHERE t.date > %s\", (1,))\n"
    )
    errori = violazioni(sorgenti)
    assert not any(e.startswith("(C) api/queries.py") for e in errori)
    assert any(e.startswith("(D) api/queries.py:") for e in errori), errori


def test_istruzione_con_valuta_o_solo_nullita_e_verde():
    testo = (
        'def f(cur, v):\n'
        '    """Docstring che cita SELECT amount_base senza valuta: ignorata."""\n'
        '    cur.execute("SELECT t.amount_base, t.base_currency "\n'
        '                f"FROM transactions t WHERE t.date > {v}")\n'
        '    cur.execute("SELECT COUNT(*) FROM transactions WHERE amount_base IS NULL")\n'
    )
    assert violazioni({"api/nuovo.py": testo}) == []


def test_controprova_statement_sql_senza_valuta_e_rosso():
    testo = ("SELECT 1 FROM transactions WHERE base_currency = 'EUR';\n"
             "SELECT SUM(amount_base)\nFROM transactions;\n")
    errori = violazioni({"analytics/sql/nuovo.sql": testo})
    assert any(e.startswith("(D) analytics/sql/nuovo.sql:2") for e in errori), errori
