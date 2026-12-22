"""L'immagine del job di ingestione deve contenere ogni pacchetto del repo che i passi
dell'ingest importano, anche in modo transitivo (stesso spirito di
api/tests/test_dockerfile_api.py).
il passo `paypal` (connectors/enablebanking/paypal.py) importa `analytics`."""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]
PACCHETTI_REPO = {p.name for p in RADICE.iterdir() if p.is_dir() and (p / "__init__.py").exists()}


def _file_di(modulo: str) -> Path | None:
    base = RADICE.joinpath(*modulo.split("."))
    for cand in (base.with_suffix(".py"), base / "__init__.py"):
        if cand.exists():
            return cand
    return None


def _import_diretti(f: Path, pacchetto: str) -> set[str]:
    out: set[str] = set()
    for nodo in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
        if isinstance(nodo, ast.Import):
            out |= {a.name for a in nodo.names}
        elif isinstance(nodo, ast.ImportFrom):
            if nodo.level == 0 and nodo.module:
                out.add(nodo.module)
            elif nodo.level > 0:
                parti = pacchetto.split(".")[: len(pacchetto.split(".")) - nodo.level + 1]
                out.add(".".join(parti + ([nodo.module] if nodo.module else [])))
    return {m for m in out if m.split(".")[0] in PACCHETTI_REPO}


def _chiusura(entrate: list[str]) -> set[str]:
    visti: set[str] = set()
    coda = list(entrate)
    while coda:
        mod = coda.pop()
        if mod in visti:
            continue
        visti.add(mod)
        f = _file_di(mod)
        if f is None:
            continue
        pacchetto = mod if f.name == "__init__.py" else mod.rsplit(".", 1)[0]
        coda.extend(_import_diretti(f, pacchetto) - visti)
    return visti


def _moduli_dell_ingest() -> list[str]:
    spec = importlib.util.spec_from_file_location("run_ingestion", RADICE / "jobs" / "run_ingestion.py")
    ri = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ri)
    return [ri.module_for(n) for n in ri.all_steps()]


def test_ogni_pacchetto_importato_dall_ingest_e_nell_immagine_jobs():
    righe = (RADICE / "worker" / "Dockerfile").read_text(encoding="utf-8").splitlines()
    copiati = {r.split()[1].rstrip("/") for r in righe if r.startswith("COPY ")}
    radici = {m.split(".")[0] for m in _chiusura(_moduli_dell_ingest())}
    mancanti = sorted(r for r in radici if r not in copiati)
    assert not mancanti, f"importati dall'ingest ma non copiati in worker/Dockerfile: {mancanti}"
    assert "analytics" in radici                       # il passo paypal c'e' davvero
