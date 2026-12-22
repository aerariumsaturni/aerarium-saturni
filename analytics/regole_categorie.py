"""Regole deterministiche di categoria + correzione manuale.

Lato SCRITTURA delle categorie non-AI (il lato lettura, con la precedenza, e'
`analytics/categorie.py`):

- `applica_regole`: per ogni movimento SENZA correzione manuale calcola la regola che
  corrisponde e scrive `category_rule` / `category_rule_id` / `category_rule_at`. Gira ogni
  notte come passo `categorie` dell'ingestione (`jobs/run_ingestion.py`), senza AI.
  Non tocca MAI `category_manual` ne' `category_ai` (ogni fonte ha le sue colonne; chi
  vince lo decide la precedenza in lettura: manuale > regola > ai).
- `correggi_categoria`: la correzione manuale dell'utente (endpoint
  `POST /api/movimenti/{id}/categoria`), con creazione opzionale di una regola per quella
  controparte (origine 'manuale').

Proprieta' ferme:
- IDEMPOTENZA: si scrive solo dove l'esito cambia; un secondo run fa 0 UPDATE.
- Le regole SEED vivono nel codice (`SEED`) e si sincronizzano nella tabella a ogni run.
- A built-in rule that leaves the code, or whose pattern changes there, STAYS ACTIVE in the
  databases that already have it: an update never takes a category away from a movement. To
  switch one off on purpose, write a migration that sets `active = FALSE`: the sync leaves it off.
- Ordine di valutazione: prima le regole MANUALI (la piu' recente vince), poi le seed
  nell'ordine di `SEED` (le piu' specifiche stanno prima, es. «Migros Restaurant» prima
  di «Migros»). La prima che corrisponde decide. A rule no longer in the code keeps the place
  of its category, so it still comes before the categories it used to come before.
- Categorie validate contro la tassonomia chiusa (`analytics/categorie.CATEGORIE`): una
  regola fuori tassonomia o con regex invalida viene SCARTATA con warning, mai corretta in silenzio.
- Perimetro: tutti i movimenti tranne quelli dei conti IBKR (dividendi, trade: non sono
  spese di consumo).
- Privacy: nelle seed solo catene nazionali o internazionali e parole generiche, mai nomi di
  persona ne' esercizi locali. I nomi delle regole MANUALI stanno solo nel DB.

CLI (credenziali SOLO da variabili d'ambiente / .env git-ignored):
    python -m analytics.regole_categorie [--dry-run]
Exit code: 0 ok, 2 configurazione (env mancanti), 3 errore DB.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from typing import Any, Optional

from analytics.categorie import CATEGORIE, categoria_valida

ORIGINE_SEED = "seed"
ORIGINE_MANUALE = "manuale"
CAMPI = ("counterparty", "description", "testo", "category_tech")
CONFRONTI = ("regex", "uguale")
DIREZIONI = ("uscita", "entrata", "tutte")
_SORGENTE_ESCLUSA = "ibkr"


@dataclass(frozen=True)
class RegolaSeed:
    """Regola definita nel codice. `pattern` regex: confronto senza maiuscole."""

    field: str
    pattern: str
    category: str
    direction: str = "uscita"
    match: str = "regex"
    note: Optional[str] = None


def _t(pattern: str, categoria: str, direzione: str = "uscita",
       note: Optional[str] = None) -> RegolaSeed:
    """Regola regex sul TESTO (controparte + descrizione)."""
    return RegolaSeed("testo", pattern, categoria, direzione, "regex", note)


# Seed: controparti ricorrenti e parole chiave comuni. Parola intera (\b) per evitare falsi positivi.
# ORDINE = PRIORITA': le specifiche prima delle generiche.
SEED: tuple[RegolaSeed, ...] = (
    # --- categoria tecnica della banca (ex REGOLE_PRE_PASS di ai/categorize.py) ---
    RegolaSeed("category_tech", "EXCHANGE", "Trasferimenti e giroconti", "tutte", "uguale",
               "cambio valuta: movimento di denaro, non un costo"),
    RegolaSeed("category_tech", "FEE", "Commissioni bancarie", "uscita", "uguale"),
    RegolaSeed("category_tech", "ATM", "Contanti", "uscita", "uguale", "prelievo Revolut"),
    # --- affitto e assicurazioni (fisse principali) ---
    _t(r"\b(?:affitto|miete|mietzins|loyer|canone di locazione)\b", "Affitto",
       note="parola chiave nella causale"),
    _t(r"\b(?:assicurazion[ei]|versicherung(?:en)?|krankenkasse|cassa malati|assurances?|"
       r"helsana|swica|sanitas|visana|assura|concordia|kpt|atupri|groupe mutuel|css|"
       r"sympany|[oö]kk|egk|axa|allianz|mobiliar|baloise|swiss life)\b", "Assicurazioni",
       # NON «helvetia» ne' «generali» da sole: possono essere nomi di ristoranti
       note="casse malati svizzere e compagnie nazionali"),
    # --- utenze e telecomunicazioni ---
    _t(r"\b(?:serafe|swisscom|sunrise|salt mobile|enel|edison energia)\b",
       "Casa e utenze"),
    # --- abbonamenti e digitale ---
    _t(r"\b(?:amazon prime|prime video)\b", "Abbonamenti e digitale"),
    _t(r"\b(?:apple\.com/bill|icloud|netflix|spotify|disney ?plus|youtube premium|anthropic|"
       r"claude\.ai|openai|chatgpt|dropbox|google one|google storage)\b",
       "Abbonamenti e digitale"),
    # --- investimenti ---
    _t(r"\b(?:interactive brokers|ibkr)\b", "Investimenti"),
    # --- ristoranti (prima dei supermercati: «Migros Restaurant», «Uber Eats») ---
    _t(r"\b(?:migros restaurant|coop restaurant|uber ?eats|just eat|deliveroo|glovo)\b",
       "Ristoranti e bar"),
    _t(r"\b(?:mcdonald'?s|starbucks|burger king|autogrill|brezelk[oö]nig|"
       r"pizzeria|trattoria|osteria|ristorante|restaurant|caff[eè]'?|bar|birrificio|"
       r"brauerei|bierhalle|pasticceria|gelateria|bistro|cafe|caf[eé]|coffee|pub|sushi|kebab|"
       r"burger|brasserie)\b", "Ristoranti e bar"),
    # --- spesa alimentare ---
    _t(r"\b(?:migros|migrolino|coop|denner|lidl|aldi|volg|spar|carrefour|esselunga|"
       r"penny|conad|pam|eurospin|ipercoop|"
       r"supermercat[io]|panificio|panetteria|b[aä]ckerei)\b", "Spesa alimentare"),
    # --- trasporti ---
    _t(r"\b(?:sbb|cff|ffs|trenitalia|italo ?treno|sncf|"
       r"uber|lyft|lime|free ?now|bolt|mobility|azienda ?trasporti|area servizio|tamoil|esso|agip|q8|taxi)\b",
       "Trasporti"),
    # --- viaggi ---
    _t(r"\b(?:easyjet|ryanair|wizz|ita airways|lufthansa|vueling|airbnb|booking\.com|"
       r"expedia|trivago|hotel|aeroport\w*|airport|swiss intl|swiss international air ?lines)\b",
       "Viaggi"),
    # --- shopping ---
    _t(r"\b(?:amazon\w*|amzn\w*|decathlon|ikea|zalando|uniqlo|zara|h&m|galaxus|digitec|"
       r"manor|interdiscount|media ?markt)\b", "Shopping"),
    # --- salute e benessere ---
    _t(r"\b(?:farmacia|apotheke|pharmacie|pharmacy|toppharm|amavita|sun store|dropa|"
       r"fitness)\b", "Salute e benessere"),
    # --- contanti e commissioni dalla causale (Buddy Bank non ha sempre la tecnica) ---
    _t(r"\b(?:prelievo|bancomat|geldautomat|cash withdrawal)\b", "Contanti"),
    _t(r"\b(?:commissioni|imposta di bollo)\b", "Commissioni bancarie"),
    # --- giroconti verso i propri conti Revolut (Buddy -> Revolut) ---
    _t(r"revolut\*\*", "Trasferimenti e giroconti", note="ricarica Revolut da Buddy Bank"),
    # --- more generic words and chains of the neighbouring countries. They stay LAST, so
    # they only reach movements no rule above decides: no category given by a rule changes. They
    # do win over the language model, like every rule.
    _t(r"\b(?:insurance|unipol\w*|reale mutua|groupama|maif)\b", "Assicurazioni"),
    _t(r"\b(?:bolletta|energia elettrica|stadtwerke|elektrizit[aä]tswerk\w*|services industriels|"
       r"electricity|vodafone|fastweb|iliad|wind ?tre|telekom|engie|edf|plenitude)\b",
       "Casa e utenze"),
    _t(r"\b(?:rewe|edeka|kaufland|auchan|monoprix|intermarch[eé]|despar|billa|supermarkt|"
       r"supermarch[eé]|supermarket|boulangerie|bakery)\b", "Spesa alimentare"),
    _t(r"\b(?:postauto|autopostale|carpostal|bls|[oö]bb|deutsche bahn|flixbus|trasporti pubblici|"
       r"verkehrsbetriebe|transports publics|parcheggio|parking|parkhaus|tankstelle|shell)\b",
       "Trasporti"),
    _t(r"\b(?:palestra|gym|fitnesscenter|drogerie|dentista|zahnarzt|dentiste)\b",
       "Salute e benessere"),
)


@dataclass(frozen=True)
class Regola:
    id: int
    field: str
    match: str
    pattern: str
    category: str
    direction: str
    origin: str
    rx: Optional[re.Pattern[str]] = None

    def corrisponde(self, counterparty: Optional[str], description: Optional[str],
                    category_tech: Optional[str], amount: float) -> bool:
        if self.direction == "uscita" and not amount < 0:
            return False
        if self.direction == "entrata" and not amount > 0:
            return False
        if self.field == "counterparty":
            testo = counterparty or ""
        elif self.field == "description":
            testo = description or ""
        elif self.field == "category_tech":
            testo = category_tech or ""
        else:
            testo = f"{counterparty or ''} {description or ''}"
        if self.match == "uguale":
            return testo.strip().casefold() == self.pattern.strip().casefold() != ""
        return bool(self.rx and self.rx.search(testo))


def _log(msg: str) -> None:
    print(f"[regole_categorie] {msg}", flush=True)


def _warn(msg: str) -> None:
    print(f"[regole_categorie] WARNING: {msg}", file=sys.stderr, flush=True)


def _e_sqlite(conn: Any) -> bool:
    return type(conn).__module__.split(".")[0] == "sqlite3"


def _dialetto(conn: Any) -> tuple[str, str]:
    """(placeholder, now) per sqlite3 / psycopg."""
    return ("?", "CURRENT_TIMESTAMP") if _e_sqlite(conn) else ("%s", "now()")


def valida_regola(field: str, match: str, pattern: str, category: str,
                  direction: str) -> Optional[re.Pattern[str]]:
    """ValueError se la regola non e' valida; ritorna la regex compilata (o None)."""
    if field not in CAMPI:
        raise ValueError(f"campo non ammesso: {field!r}")
    if match not in CONFRONTI:
        raise ValueError(f"confronto non ammesso: {match!r}")
    if direction not in DIREZIONI:
        raise ValueError(f"direzione non ammessa: {direction!r}")
    if not categoria_valida(category):
        raise ValueError(f"categoria fuori tassonomia: {category!r}")
    if not (pattern or "").strip():
        raise ValueError("pattern vuoto")
    if match == "regex":
        try:
            return re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f"regex non valida {pattern!r}: {exc}") from exc
    return None


# --------------------------------------------------------------------- seed e carico

def sincronizza_seed(conn: Any, seed: tuple[RegolaSeed, ...] = SEED) -> dict[str, int]:
    """Allinea le regole 'seed' del DB al codice: inserisce le mancanti, aggiorna
    categoria/nota e riattiva le presenti. A stored rule that is no longer in the code is left
    exactly as it is (`conservate` counts the active ones): it may be what gives a category to
    the movements of this install."""
    ph, now = _dialetto(conn)
    cur = conn.cursor()
    cur.execute("SELECT id, field, match, pattern, direction, category, active, note "
                "FROM category_rules WHERE origin = 'seed'")
    nel_db = {(r[1], r[2], r[3], r[4]): r for r in cur.fetchall()}
    esito = {"inserite": 0, "aggiornate": 0, "conservate": 0}
    chiavi_codice = set()
    for s in seed:
        valida_regola(s.field, s.match, s.pattern, s.category, s.direction)  # bug di codice: esplode
        k = (s.field, s.match, s.pattern, s.direction)
        chiavi_codice.add(k)
        r = nel_db.get(k)
        if r is None:
            cur.execute(
                "INSERT INTO category_rules (field, match, pattern, category, direction, "
                f"origin, active, note) VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, 'seed', TRUE, {ph})",
                (s.field, s.match, s.pattern, s.category, s.direction, s.note))
            esito["inserite"] += 1
        elif r[5] != s.category or not r[6] or r[7] != s.note:
            cur.execute(f"UPDATE category_rules SET category = {ph}, active = TRUE, note = {ph}, "
                        f"updated_at = {now} WHERE id = {ph}", (s.category, s.note, r[0]))
            esito["aggiornate"] += 1
    esito["conservate"] = sum(1 for k, r in nel_db.items() if k not in chiavi_codice and r[6])
    return esito


def carica_regole(conn: Any, seed: tuple[RegolaSeed, ...] = SEED) -> list[Regola]:
    """Regole ATTIVE e valide, in ordine di priorita' (manuali recenti, poi seed in
    ordine di codice). Le invalide si scartano con warning.

    A seed no longer in the code goes right after the first one of its field and category."""
    ordine_seed = {(s.field, s.match, s.pattern, s.direction): i for i, s in enumerate(seed)}
    posto_categoria: dict[tuple[str, str], int] = {}
    for i, s in enumerate(seed):
        posto_categoria.setdefault((s.field, s.category), i)
    cur = conn.cursor()
    cur.execute("SELECT id, field, match, pattern, category, direction, origin "
                "FROM category_rules WHERE active = TRUE")
    regole: list[tuple[tuple, Regola]] = []
    for rid, field, match, pattern, category, direction, origin in cur.fetchall():
        try:
            rx = valida_regola(field, match, pattern, category, direction)
        except ValueError as exc:
            _warn(f"regola id={rid} scartata: {exc}")
            continue
        regola = Regola(int(rid), field, match, pattern, category, direction, origin, rx)
        if origin == ORIGINE_MANUALE:
            chiave = (0, -int(rid))
        else:
            nel_codice = ordine_seed.get((field, match, pattern, direction))
            if nel_codice is not None:
                chiave = (1, nel_codice, 0, int(rid))
            else:
                chiave = (1, posto_categoria.get((field, category), len(seed)), 1, int(rid))
        regole.append((chiave, regola))
    return [r for _k, r in sorted(regole, key=lambda x: x[0])]


def trova_regola(regole: list[Regola], counterparty: Optional[str], description: Optional[str],
                 category_tech: Optional[str], amount: float) -> Optional[Regola]:
    for r in regole:
        if r.corrisponde(counterparty, description, category_tech, amount):
            return r
    return None


# --------------------------------------------------------------------- applicazione

def _calcola(conn: Any, seed: tuple[RegolaSeed, ...], solo_controparte: Optional[str],
             ) -> tuple[dict[str, int], list[tuple[Optional[str], Optional[int], int]]]:
    """Sincronizza le seed e calcola quali righe cambierebbero (nessun UPDATE)."""
    ph, _now = _dialetto(conn)
    esito: dict[str, int] = {"seed_inserite": 0, "seed_aggiornate": 0, "seed_conservate": 0}
    s = sincronizza_seed(conn, seed)
    esito.update({f"seed_{k}": v for k, v in s.items()})
    regole = carica_regole(conn, seed)
    cur = conn.cursor()
    filtro, params = "", ()
    if solo_controparte is not None:
        filtro, params = f"AND t.counterparty = {ph} ", (solo_controparte,)
    cur.execute(
        "SELECT t.id, t.counterparty, t.description, t.category, t.amount, "
        "       t.category_rule, t.category_rule_id "
        "FROM transactions t JOIN accounts a ON a.id = t.account_id "
        f"WHERE a.source <> '{_SORGENTE_ESCLUSA}' AND t.category_manual IS NULL {filtro}",
        params)
    righe = cur.fetchall()
    esito.update({"esaminate": len(righe), "regole_attive": len(regole), "coperte": 0,
                  "scritte": 0, "azzerate": 0})
    da_scrivere: list[tuple[Optional[str], Optional[int], int]] = []
    for tx_id, cp, desc, cat_tec, amount, cat_rule, rule_id in righe:
        r = trova_regola(regole, cp, desc, cat_tec, float(amount))
        nuova = (r.category, r.id) if r else (None, None)
        if r:
            esito["coperte"] += 1
        attuale = (cat_rule, int(rule_id) if rule_id is not None else None)
        if nuova != attuale:
            da_scrivere.append((nuova[0], nuova[1], int(tx_id)))
            if r is None:
                esito["azzerate"] += 1
    return esito, da_scrivere


def applica_regole(conn: Any, *, dry_run: bool = False, seed: tuple[RegolaSeed, ...] = SEED,
                   solo_controparte: Optional[str] = None, commit: bool = True) -> dict[str, int]:
    """Sincronizza le seed e applica le regole ai movimenti senza correzione manuale.

    Scrive solo dove l'esito (categoria, regola) cambia: idempotente. Una riga che non
    corrisponde piu' a nessuna regola (regola disattivata) torna senza categoria da regola.
    `solo_controparte`: limita ai movimenti di quella controparte (dopo una correzione).
    """
    ph, now = _dialetto(conn)
    if dry_run:
        # Dry-run FEDELE: sincronizza le seed dentro un SAVEPOINT,
        # conta, poi annulla tutto. Su un DB vergine dice quante righe il run vero
        # scriverebbe (prima diceva 0 perche' le seed non c'erano ancora).
        cur = conn.cursor()
        cur.execute("SAVEPOINT regole_dry_run")
        try:
            esito, da_scrivere = _calcola(conn, seed, solo_controparte)
        finally:
            cur.execute("ROLLBACK TO SAVEPOINT regole_dry_run")
            cur.execute("RELEASE SAVEPOINT regole_dry_run")
        esito["cambierebbero"] = len(da_scrivere)
        _log(f"dry-run: {len(da_scrivere)} righe cambierebbero, nessuna scrittura.")
        return esito
    esito, da_scrivere = _calcola(conn, seed, solo_controparte)
    cur = conn.cursor()
    for categoria, rid, tx_id in da_scrivere:
        cur.execute(
            f"UPDATE transactions SET category_rule = {ph}, category_rule_id = {ph}, "
            f"category_rule_at = {now if categoria else 'NULL'} "
            f"WHERE id = {ph} AND category_manual IS NULL",
            (categoria, rid, tx_id))
        esito["scritte"] += cur.rowcount
    if commit:
        conn.commit()
    return esito


# ----------------------------------------------------------------- correzione manuale

class SenzaControparte(ValueError):
    """Una regola chiesta per un movimento senza controparte (-> 400)."""


class MovimentoSconosciuto(LookupError):
    """Il movimento richiesto non esiste (-> 404)."""


def correggi_categoria(conn: Any, tx_id: int, categoria: str,
                       crea_regola: bool = False) -> dict[str, Any]:
    """Scrive la correzione MANUALE di un movimento (vince su regola e AI).

    `crea_regola`: crea/aggiorna anche una regola di origine 'manuale' per la controparte
    di quel movimento (confronto esatto, stessa direzione) e la applica subito agli altri
    movimenti della stessa controparte. ValueError se la categoria e' fuori tassonomia o
    se si chiede una regola per un movimento senza controparte; MovimentoSconosciuto se
    l'id non esiste. Nessun altro campo del movimento e' modificabile da qui.
    """
    if not categoria_valida(categoria):
        raise ValueError(f"Categoria fuori tassonomia: {categoria!r}")
    ph, now = _dialetto(conn)
    cur = conn.cursor()
    cur.execute(f"SELECT id, counterparty, amount FROM transactions WHERE id = {ph}", (int(tx_id),))
    riga = cur.fetchone()
    if riga is None:
        raise MovimentoSconosciuto(tx_id)
    _id, controparte, amount = riga
    if crea_regola and not (controparte or "").strip():
        raise SenzaControparte("Il movimento non ha una controparte: impossibile creare una regola")
    try:
        cur.execute(f"UPDATE transactions SET category_manual = {ph}, category_manual_at = {now} "
                    f"WHERE id = {ph}", (categoria, int(tx_id)))
        regola_id = None
        if crea_regola:
            direzione = "uscita" if float(amount) < 0 else "entrata"
            cur.execute(
                "INSERT INTO category_rules (field, match, pattern, category, direction, origin, "
                f"active) VALUES ('counterparty', 'uguale', {ph}, {ph}, {ph}, 'manuale', TRUE) "
                "ON CONFLICT (origin, field, match, pattern, direction) DO UPDATE SET "
                f"category = excluded.category, active = TRUE, updated_at = {now}",
                (controparte.strip(), categoria, direzione))
            cur.execute("SELECT id FROM category_rules WHERE origin = 'manuale' AND "
                        f"field = 'counterparty' AND match = 'uguale' AND pattern = {ph} "
                        f"AND direction = {ph}", (controparte.strip(), direzione))
            regola_id = int(cur.fetchone()[0])
            applica_regole(conn, solo_controparte=controparte, commit=False)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"id": int(tx_id), "categoria": categoria, "regola_id": regola_id}


# ------------------------------------------------------------------------------ CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m analytics.regole_categorie",
        description="Applica le regole di categoria ai movimenti senza correzione manuale.")
    parser.add_argument("--dry-run", action="store_true",
                        help="conta cosa cambierebbe, senza scrivere (seed comprese)")
    args = parser.parse_args(argv)

    import os
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    mancanti = [k for k in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")
                if not os.environ.get(k)]
    if mancanti:
        print(f"[regole_categorie] ERRORE: env mancanti: {', '.join(mancanti)}", file=sys.stderr)
        return 2
    try:
        import psycopg
        conn = psycopg.connect(
            host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
            port=os.environ.get("POSTGRES_PORT", "5432"),
            user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
            dbname=os.environ["POSTGRES_DB"])
    except Exception as exc:  # noqa: BLE001
        print(f"[regole_categorie] ERRORE: connessione DB fallita: {exc}", file=sys.stderr)
        return 3
    try:
        esito = applica_regole(conn, dry_run=args.dry_run)
    except Exception as exc:  # noqa: BLE001
        print(f"[regole_categorie] ERRORE DB: {exc}", file=sys.stderr)
        return 3
    finally:
        conn.close()
    _log(" ".join(f"{k}={v}" for k, v in esito.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["SEED", "CATEGORIE", "applica_regole", "correggi_categoria", "carica_regole",
           "sincronizza_seed", "trova_regola", "valida_regola", "MovimentoSconosciuto"]
