#!/usr/bin/env python3
"""Provisioning idempotente di Metabase via API.

Cosa fa, tutto in modo ri-eseguibile senza creare duplicati:
  1. Completa il setup iniziale (crea l'utente admin) se non gia' fatto.
  2. Aggiunge il Postgres dati come data source (se assente).
  3. Crea le domande SQL native (Allocazione per strumento, Allocazione per tipo,
     Net Worth nel tempo) e le mette in una dashboard "Patrimonio" (best-effort).
     Archivia la vecchia "Asset Allocation" per categoria (sostituita).

Segreti: admin email/password vivono SOLO in .env (git-ignored).
Se MB_ADMIN_PASSWORD manca, ne viene generata una robusta e scritta in .env,
con lo stesso approccio usato per POSTGRES_PASSWORD.

Uso:
    .venv/bin/python dashboards/provision_metabase.py
"""
from __future__ import annotations

import os
import re
import secrets
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

# --- Percorsi e costanti ---------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = REPO_ROOT / ".env"

MB_BASE_URL = os.environ.get("MB_BASE_URL", "http://127.0.0.1:3000")
DATASOURCE_NAME = "Fintech (dati)"
DASHBOARD_NAME = "Patrimonio"

# Domande SQL native da creare. Le query usano colonne verificate sullo schema
# reale arricchito: positions.market_value_base (valuta base,
# comparabile tra valute), positions.sub_category (ETF vs azioni),
# net_worth_snapshots.breakdown_json->>'cash' (componente liquidità).
#
# Foto istantanee = ultima data disponibile (max as_of_date / max snapshot_date),
# così l'allocazione riflette sempre l'ultimo import.
QUESTIONS = [
    {
        # Allocazione per SINGOLO strumento + cash, in valuta base (EUR). Sostituisce
        # la vecchia "Asset Allocation" per categoria (somma di valute native, imprecisa).
        "name": "Allocazione per strumento",
        "sql": (
            "SELECT symbol AS nome, market_value_base AS valore_eur\n"
            "FROM positions WHERE as_of_date = (SELECT max(as_of_date) FROM positions)\n"
            "UNION ALL\n"
            "SELECT 'Cash', (breakdown_json->>'cash')::numeric\n"
            "FROM net_worth_snapshots "
            "WHERE snapshot_date = (SELECT max(snapshot_date) FROM net_worth_snapshots)\n"
            "ORDER BY valore_eur DESC"
        ),
        "display": "pie",
    },
    {
        # Allocazione per TIPO: ETF vs Azioni (sub_category) vs Cash, in valuta base.
        "name": "Allocazione per tipo",
        "sql": (
            # Raggruppamento "umano": ETF a sé; COMMON/ADR/GDR/PREFERRED → "Azioni"
            # (sono tutte equity, cambia solo il contenitore di quotazione). Qualsiasi
            # altro sub_category (o NULL) → "Altro", così resta visibile e non sparisce
            # dentro "Azioni" (es. obbligazioni/REIT futuri).
            "SELECT CASE\n"
            "         WHEN sub_category = 'ETF' THEN 'ETF'\n"
            "         WHEN sub_category IN ('COMMON','ADR','GDR','PREFERRED') THEN 'Azioni'\n"
            "         ELSE 'Altro'\n"
            "       END AS tipo, sum(market_value_base) AS valore_eur\n"
            "FROM positions WHERE as_of_date = (SELECT max(as_of_date) FROM positions)\n"
            "GROUP BY 1\n"
            "UNION ALL\n"
            "SELECT 'Cash', (breakdown_json->>'cash')::numeric\n"
            "FROM net_worth_snapshots "
            "WHERE snapshot_date = (SELECT max(snapshot_date) FROM net_worth_snapshots)\n"
            "ORDER BY valore_eur DESC"
        ),
        "display": "pie",
    },
    {
        # Curva Net Worth: si popola quando lo storico avrà più giorni (Period ampio).
        "name": "Net Worth nel tempo",
        "sql": "SELECT snapshot_date, net_worth "
               "FROM net_worth_snapshots ORDER BY 1",
        "display": "line",
    },
]

# Card obsolete da archiviare (idempotente): la vecchia "Asset Allocation" per
# categoria sommava valute native (EUR+USD), imprecisa. Sostituita da quelle sopra.
OBSOLETE_QUESTIONS = ["Asset Allocation"]


# --- Gestione .env ---------------------------------------------------------
def upsert_env_var(key: str, value: str) -> None:
    """Scrive/aggiorna KEY=value in .env senza toccare le altre righe.

    Stesso approccio idempotente usato per POSTGRES_PASSWORD: se la chiave esiste
    la rimpiazza, altrimenti la appende. Il file .env resta git-ignored.
    """
    line = f"{key}={value}"
    if ENV_PATH.exists():
        text = ENV_PATH.read_text()
        pattern = re.compile(rf"^{re.escape(key)}=.*$", re.MULTILINE)
        if pattern.search(text):
            text = pattern.sub(line, text)
        else:
            if text and not text.endswith("\n"):
                text += "\n"
            text += line + "\n"
        ENV_PATH.write_text(text)
    else:
        ENV_PATH.write_text(line + "\n")
    os.environ[key] = value


def ensure_admin_credentials() -> tuple[str, str]:
    """Garantisce email e password admin, generando la password se assente."""
    email = os.environ.get("MB_ADMIN_EMAIL", "").strip()
    if not email:
        raise SystemExit(
            "MB_ADMIN_EMAIL is not set: add the admin email to .env before provisioning Metabase."
        )

    password = os.environ.get("MB_ADMIN_PASSWORD")
    if not password:
        # Password robusta: Metabase richiede >= 8 char con varieta'.
        # token_urlsafe da entropia ampia; aggiungiamo un suffisso per soddisfare
        # eventuali requisiti di complessita' (maiusc/minusc/cifra).
        password = secrets.token_urlsafe(18) + "A1!"
        upsert_env_var("MB_ADMIN_PASSWORD", password)
        print(f"[env] MB_ADMIN_PASSWORD generata e salvata in {ENV_PATH}")
    return email, password


# --- Client Metabase -------------------------------------------------------
class Metabase:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(base_url=self.base_url, timeout=30.0)
        self.session_token: str | None = None

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.session_token:
            h["X-Metabase-Session"] = self.session_token
        return h

    def properties(self) -> dict:
        r = self.client.get("/api/session/properties")
        r.raise_for_status()
        return r.json()

    def setup(self, email: str, password: str) -> bool:
        """Completa il setup iniziale. Ritorna True se ha creato l'admin,
        False se il setup era gia' fatto (idempotenza)."""
        props = self.properties()
        if props.get("has-user-setup"):
            print("[setup] admin gia' configurato, salto la creazione.")
            return False
        token = props.get("setup-token")
        if not token:
            raise RuntimeError(
                "setup non completato ma setup-token assente: "
                "probabilmente il setup e' stato avviato altrove. Riprova."
            )
        payload = {
            "token": token,
            "user": {
                "first_name": "Admin",
                "last_name": "Metabase",
                "email": email,
                "password": password,
                "site_name": "Fintech Dashboard",
            },
            "prefs": {
                "site_name": "Fintech Dashboard",
                "allow_tracking": False,  # privacy: niente telemetria
            },
        }
        r = self.client.post("/api/setup", json=payload, headers=self._headers())
        r.raise_for_status()
        self.session_token = r.json()["id"]
        print("[setup] admin creato e sessione attiva.")
        return True

    def login(self, email: str, password: str) -> None:
        r = self.client.post(
            "/api/session",
            json={"username": email, "password": password},
            headers={"Content-Type": "application/json"},
        )
        r.raise_for_status()
        self.session_token = r.json()["id"]
        print("[login] sessione admin attiva.")

    # --- Datasource ---
    def find_database(self, name: str) -> dict | None:
        r = self.client.get("/api/database", headers=self._headers())
        r.raise_for_status()
        data = r.json()
        items = data.get("data", data) if isinstance(data, dict) else data
        for db in items:
            if db.get("name") == name:
                return db
        return None

    def add_postgres_database(self, name: str) -> dict:
        existing = self.find_database(name)
        if existing:
            print(f"[datasource] '{name}' gia' presente (id={existing['id']}), salto.")
            return existing
        payload = {
            "name": name,
            "engine": "postgres",
            "details": {
                # rete interna Docker: Postgres NON e' pubblicato fuori (sicurezza.md reg.5)
                "host": "postgres",
                "port": 5432,
                "dbname": os.environ["POSTGRES_DB"],
                "user": os.environ["POSTGRES_USER"],
                "password": os.environ["POSTGRES_PASSWORD"],
                "ssl": False,
            },
            "is_full_sync": True,
        }
        r = self.client.post("/api/database", json=payload, headers=self._headers())
        r.raise_for_status()
        db = r.json()
        print(f"[datasource] '{name}' creato (id={db['id']}).")
        return db

    # --- Cards (domande SQL native) ---
    def find_card(self, name: str) -> dict | None:
        r = self.client.get("/api/card", headers=self._headers())
        r.raise_for_status()
        for card in r.json():
            if card.get("name") == name and not card.get("archived"):
                return card
        return None

    def archive_card(self, name: str) -> bool:
        """Archivia una card obsoleta se presente. Idempotente: se assente, no-op.

        Ritorna True se ha archiviato qualcosa. Le card archiviate spariscono dalle
        dashboard automaticamente lato Metabase.
        """
        existing = self.find_card(name)
        if not existing:
            return False
        r = self.client.put(
            f"/api/card/{existing['id']}",
            json={"archived": True},
            headers=self._headers(),
        )
        r.raise_for_status()
        print(f"[card] '{name}' obsoleta archiviata (id={existing['id']}).")
        return True

    def card_detail(self, card_id: int) -> dict:
        """Dettaglio completo della card (la lista /api/card NON include la SQL)."""
        r = self.client.get(f"/api/card/{card_id}", headers=self._headers())
        r.raise_for_status()
        return r.json()

    @staticmethod
    def _native_sql_of(detail: dict) -> str | None:
        """Estrae la SQL nativa dal dettaglio card, tollerando 2 formati Metabase:
        - legacy:  dataset_query.native.query
        - MBQL v0.62+: dataset_query.stages[0].native
        """
        dq = detail.get("dataset_query", {}) or {}
        legacy = dq.get("native", {})
        if isinstance(legacy, dict) and legacy.get("query") is not None:
            return legacy["query"]
        stages = dq.get("stages") or []
        for st in stages:
            if isinstance(st, dict) and st.get("native") is not None:
                return st["native"]
        return None

    def create_native_card(self, name: str, sql: str, db_id: int, display: str) -> dict:
        existing = self.find_card(name)
        if existing:
            # Aggiorna la SQL/display se la card esiste gia' (refinement query):
            # mantiene l'idempotenza ma propaga le modifiche al SELECT. Il dettaglio
            # (con la SQL) va letto col GET singolo: la lista non la espone.
            detail = self.card_detail(existing["id"])
            current_sql = self._native_sql_of(detail)
            needs_update = current_sql != sql or detail.get("display") != display
            if needs_update:
                r = self.client.put(
                    f"/api/card/{existing['id']}",
                    json={
                        "dataset_query": {
                            "type": "native",
                            "native": {"query": sql},
                            "database": db_id,
                        },
                        "display": display,
                    },
                    headers=self._headers(),
                )
                r.raise_for_status()
                print(f"[card] '{name}' aggiornata (id={existing['id']}).")
                return r.json()
            print(f"[card] '{name}' gia' presente e aggiornata (id={existing['id']}), salto.")
            return existing
        payload = {
            "name": name,
            "dataset_query": {
                "type": "native",
                "native": {"query": sql},
                "database": db_id,
            },
            "display": display,
            "visualization_settings": {},
        }
        r = self.client.post("/api/card", json=payload, headers=self._headers())
        r.raise_for_status()
        card = r.json()
        print(f"[card] '{name}' creata (id={card['id']}).")
        return card

    # --- Dashboard ---
    def find_dashboard(self, name: str) -> dict | None:
        r = self.client.get("/api/dashboard", headers=self._headers())
        r.raise_for_status()
        for d in r.json():
            if d.get("name") == name and not d.get("archived"):
                return d
        return None

    def create_dashboard(self, name: str) -> dict:
        existing = self.find_dashboard(name)
        if existing:
            print(f"[dashboard] '{name}' gia' presente (id={existing['id']}), salto.")
            return existing
        r = self.client.post(
            "/api/dashboard", json={"name": name}, headers=self._headers()
        )
        r.raise_for_status()
        d = r.json()
        print(f"[dashboard] '{name}' creata (id={d['id']}).")
        return d

    def dashboard_card_ids(self, dashboard_id: int) -> set[int]:
        r = self.client.get(f"/api/dashboard/{dashboard_id}", headers=self._headers())
        r.raise_for_status()
        d = r.json()
        return {dc.get("card_id") for dc in d.get("dashcards", []) if dc.get("card_id")}

    def add_cards_to_dashboard(self, dashboard_id: int, cards: list[dict]) -> None:
        present = self.dashboard_card_ids(dashboard_id)
        to_add = [c for c in cards if c["id"] not in present]
        if not to_add:
            print("[dashboard] tutte le card gia' presenti, niente da aggiungere.")
            return
        dashcards = []
        for i, card in enumerate(to_add):
            dashcards.append({
                "id": -(i + 1),  # id negativo = nuova dashcard
                "card_id": card["id"],
                "row": i * 6,
                "col": 0,
                "size_x": 12,
                "size_y": 6,
            })
        # PUT /api/dashboard/:id/cards aggiorna l'intero set di dashcard.
        existing_dashcards = self._existing_dashcards(dashboard_id)
        r = self.client.put(
            f"/api/dashboard/{dashboard_id}/cards",
            json={"cards": existing_dashcards + dashcards},
            headers=self._headers(),
        )
        r.raise_for_status()
        print(f"[dashboard] aggiunte {len(to_add)} card alla dashboard.")

    def _existing_dashcards(self, dashboard_id: int) -> list[dict]:
        r = self.client.get(f"/api/dashboard/{dashboard_id}", headers=self._headers())
        r.raise_for_status()
        out = []
        for dc in r.json().get("dashcards", []):
            out.append({
                "id": dc["id"],
                "card_id": dc["card_id"],
                "row": dc["row"],
                "col": dc["col"],
                "size_x": dc["size_x"],
                "size_y": dc["size_y"],
            })
        return out


def main() -> int:
    load_dotenv(ENV_PATH)
    for required in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
        if not os.environ.get(required):
            print(f"ERRORE: {required} mancante in .env", file=sys.stderr)
            return 2

    email, password = ensure_admin_credentials()
    mb = Metabase(MB_BASE_URL)

    # 1. Setup admin (idempotente)
    created = mb.setup(email, password)
    if not created:
        # setup gia' fatto: serve una sessione via login
        mb.login(email, password)

    # 2. Datasource Postgres (idempotente)
    db = mb.add_postgres_database(DATASOURCE_NAME)
    db_id = db["id"]

    # 3. Cards + dashboard (best-effort: un errore qui non e' fatale)
    try:
        # archivia le card sostituite (idempotente: no-op se gia' assenti)
        for obsolete in OBSOLETE_QUESTIONS:
            mb.archive_card(obsolete)
        cards = []
        for q in QUESTIONS:
            cards.append(
                mb.create_native_card(q["name"], q["sql"], db_id, q["display"])
            )
        dashboard = mb.create_dashboard(DASHBOARD_NAME)
        mb.add_cards_to_dashboard(dashboard["id"], cards)
        print("\nOK: provisioning completato.")
        print(f"   Dashboard '{DASHBOARD_NAME}': {MB_BASE_URL}/dashboard/{dashboard['id']}")
    except Exception as e:  # best-effort: il datasource e' comunque pronto
        print(f"\nATTENZIONE: card/dashboard non completate ({e!r}).", file=sys.stderr)
        print("Il data source e' configurato: si possono creare i grafici a mano.",
              file=sys.stderr)
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
