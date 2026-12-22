"""Test di ARCHITETTURA delle categorie.

La precedenza manuale > regola > ai vive in UN solo posto (`analytics/categorie.py`).
Rete di sicurezza grep-based: le colonne delle singole fonti (`category_ai`,
`category_rule`, `category_manual` e i loro `_at`/`_id`) si nominano SOLO nei moduli
autorizzati qui sotto, ciascuno col suo motivo. Un lettore che scrivesse da se'
`COALESCE(category_ai, ...)` deciderebbe la precedenza per conto suo: il test diventa rosso.
LIMITE: e' testuale (non vede un nome di colonna costruito a pezzi).
"""

from __future__ import annotations

import re
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]
_CARTELLE = ("ai", "analytics", "api", "chatservice", "connectors", "dashboards",
             "jobs", "report", "scripts")
_ESTENSIONI = {".py", ".sql", ".sh"}
_COLONNA_FONTE = re.compile(r"\bcategory_(?:ai|rule|manual)\w*\b")

AUTORIZZATI: dict[str, str] = {
    "analytics/categorie.py": "UNICO punto della precedenza (PRECEDENZA + espressioni SQL)",
    "analytics/regole_categorie.py": "scrittore: motore regole (category_rule) e correzione manuale",
    "ai/categorize.py": "scrittore della fonte ai (category_ai) e selezione delle righe scoperte",
}


def _file_produzione():
    for cartella in _CARTELLE:
        for p in (RADICE / cartella).rglob("*"):
            if p.suffix in _ESTENSIONI and "tests" not in p.parts and p.is_file():
                yield p


def violazioni(testi: dict[str, str]) -> list[str]:
    return sorted(rel for rel, testo in testi.items()
                  if rel not in AUTORIZZATI and _COLONNA_FONTE.search(testo))


def test_solo_i_moduli_autorizzati_nominano_le_fonti():
    testi = {p.relative_to(RADICE).as_posix(): p.read_text(encoding="utf-8", errors="replace")
             for p in _file_produzione()}
    assert violazioni(testi) == []


def test_controprova_un_lettore_che_decide_da_se_e_rosso():
    finto = {"api/nuovo.py": "SELECT COALESCE(t.category_ai, t.category) FROM transactions t"}
    assert violazioni(finto) == ["api/nuovo.py"]
