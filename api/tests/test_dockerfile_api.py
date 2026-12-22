"""L'immagine api deve contenere ogni pacchetto del repo che l'API importa: un
pacchetto importato ma non copiato manda il container in crash loop."""

from __future__ import annotations

import ast
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]
PACCHETTI_REPO = {p.name for p in RADICE.iterdir() if p.is_dir() and (p / "__init__.py").exists()}


def _importati(cartella: Path) -> set[str]:
    """Moduli del repo importati (anche annidati) dai file non di test."""
    out: set[str] = set()
    for f in cartella.rglob("*.py"):
        if "tests" in f.parts:
            continue
        for nodo in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            nomi = ([a.name for a in nodo.names] if isinstance(nodo, ast.Import)
                    else [nodo.module] if isinstance(nodo, ast.ImportFrom) and nodo.module and nodo.level == 0
                    else [])
            out |= {n for n in nomi if n.split(".")[0] in PACCHETTI_REPO}
    return out


def _copiati() -> list[str]:
    righe = (RADICE / "api" / "Dockerfile").read_text(encoding="utf-8").splitlines()
    return [r.split()[1] for r in righe if r.startswith("COPY ")]


def test_ogni_modulo_importato_dall_api_e_nell_immagine():
    copiati = _copiati()
    mancanti = []
    for mod in sorted(_importati(RADICE / "api")):
        parti = mod.split(".")
        percorsi = ["/".join(parti[:i]) for i in range(1, len(parti) + 1)] + ["/".join(parti) + ".py"]
        if not any(c.rstrip("/") in percorsi for c in copiati):
            mancanti.append(mod)
    assert not mancanti, f"importati dall'API ma non copiati in api/Dockerfile: {mancanti}"
