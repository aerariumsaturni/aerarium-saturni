"""Categoria di spesa EFFETTIVA di un movimento: tassonomia + precedenza.

Ogni movimento ha UNA categoria effettiva, scelta per precedenza fra tre fonti, ciascuna
registrata a parte su `transactions` (migrazioni 005 e 011):

    1. manuale -> `category_manual` (+ `category_manual_at`): correzione dell'utente;
    2. regola  -> `category_rule` (+ `category_rule_id`, `category_rule_at`): regole
                  deterministiche nell'ingestione (`analytics/regole_categorie.py`);
    3. ai      -> `category_ai` (+ `category_ai_at`): `ai/categorize.py`, job a parte.

QUESTO MODULO E' L'UNICO POSTO in cui vive la precedenza (`PRECEDENZA`): i lettori
(`api/cassa.py`, `analytics/monthly_report.py`, `ai/chat.py`, `ai/dsl.py`) chiedono qui
l'espressione SQL o il valore e non decidono nulla da soli. Lo verifica un test di
architettura (`analytics/tests/test_architettura_categorie.py`).

Nessuna dipendenza fuori dalla stdlib: lo importano anche l'immagine dell'ingestione
(regole) e quella dell'API (correzione manuale), che non contengono `ai/`.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

# Tassonomia CHIUSA delle categorie di spesa: UNICA fonte. `ai/categorize.py`
# la ri-esporta come CATEGORIE_AI e la inietta identica nel prompt; le regole e la
# correzione manuale si validano contro lo stesso insieme.
CATEGORIE: tuple[str, ...] = (
    "Spesa alimentare",
    "Ristoranti e bar",
    "Trasporti",
    "Viaggi",
    "Shopping",
    "Abbonamenti e digitale",
    "Salute e benessere",
    "Casa e utenze",
    "Affitto",            # spesa fissa principale
    "Assicurazioni",      # cassa malati e altre polizze
    "Contanti",
    "Commissioni bancarie",
    "Trasferimenti e giroconti",
    "Investimenti",
    "Donazioni",
    "Entrate",
    "Altro",
)

FONTE_MANUALE = "manuale"
FONTE_REGOLA = "regola"
FONTE_AI = "ai"

# Precedenza: la prima fonte valorizzata vince. Ordine = priorita'.
PRECEDENZA: tuple[tuple[str, str], ...] = (
    (FONTE_MANUALE, "category_manual"),
    (FONTE_REGOLA, "category_rule"),
    (FONTE_AI, "category_ai"),
)
COLONNE_CATEGORIA: frozenset[str] = frozenset(col for _f, col in PRECEDENZA)


def categoria_valida(categoria: Any) -> bool:
    """True se `categoria` appartiene alla tassonomia chiusa."""
    return isinstance(categoria, str) and categoria in CATEGORIE


def categoria_effettiva(
    manuale: Optional[str], regola: Optional[str], ai: Optional[str]
) -> tuple[Optional[str], Optional[str]]:
    """(categoria, fonte) secondo `PRECEDENZA`; (None, None) se nessuna fonte c'e'.

    Una stringa vuota o di soli spazi vale «assente» (come NULLIF(x, '') in SQL)."""
    valori = {FONTE_MANUALE: manuale, FONTE_REGOLA: regola, FONTE_AI: ai}
    for fonte, _col in PRECEDENZA:
        v = (valori[fonte] or "").strip()
        if v:
            return v, fonte
    return None, None


# --- SQL --------------------------------------------------------------------------------

def _e_sqlite(conn: Any) -> bool:
    return type(conn).__module__.split(".")[0] == "sqlite3"


def colonne_categoria(conn: Any) -> frozenset[str]:
    """Le colonne di categoria presenti in `transactions` (sottoinsieme di COLONNE_CATEGORIA).

    Serve ai lettori per funzionare su un DB non ancora migrato (prima della 011 c'e'
    solo `category_ai`; prima della 005 nessuna). Interroga il catalogo, non la tabella:
    nessuna istruzione fallita (su Postgres abortirebbe la transazione del chiamante).
    """
    cur = conn.cursor()
    if _e_sqlite(conn):
        cur.execute("PRAGMA table_info(transactions)")
        nomi = {r[1] for r in cur.fetchall()}
    else:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'transactions' AND table_schema = current_schema()"
        )
        nomi = {r[0] for r in cur.fetchall()}
    return frozenset(nomi & COLONNE_CATEGORIA)


def sql_categoria_effettiva(colonne: Iterable[str], alias: str = "t",
                            fallback_tecnica: bool = False) -> str:
    """Espressione SQL della categoria effettiva (precedenza di `PRECEDENZA`).

    `colonne`: quelle presenti (da `colonne_categoria`). `fallback_tecnica`: se nessuna
    fonte c'e', ripiega sulla categoria TECNICA della banca (`category`): e' la scelta
    di chat e report mensile, mentre la UI mostra «Non categorizzato» (nessun ripiego).
    Nessuna colonna e niente ripiego -> `NULL`.
    """
    presenti = set(colonne)
    parti = [f"NULLIF({alias}.{col}, '')" for _f, col in PRECEDENZA if col in presenti]
    if fallback_tecnica:
        parti.append(f"{alias}.category")
    if not parti:
        return "NULL"
    if len(parti) == 1:
        return parti[0]
    return f"COALESCE({', '.join(parti)})"


def sql_fonte_categoria(colonne: Iterable[str], alias: str = "t") -> str:
    """Espressione SQL della FONTE della categoria effettiva ('manuale'|'regola'|'ai'|NULL)."""
    presenti = set(colonne)
    rami = [f"WHEN NULLIF({alias}.{col}, '') IS NOT NULL THEN '{fonte}'"
            for fonte, col in PRECEDENZA if col in presenti]
    if not rami:
        return "NULL"
    return f"CASE {' '.join(rami)} ELSE NULL END"


def descrivi_fonte(colonne: Iterable[str], fallback_tecnica: bool = False) -> str:
    """Frase per la trasparenza su quale categoria sta leggendo chi chiama."""
    presenti = set(colonne)
    fonti = [f"{fonte} ({col})" for fonte, col in PRECEDENZA if col in presenti]
    testo = ("categoria effettiva: " + " > ".join(fonti)) if fonti else "nessuna fonte di categoria"
    if fallback_tecnica:
        testo += ", altrimenti la categoria tecnica della banca (category)"
    return testo
