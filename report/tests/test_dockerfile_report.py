"""L'immagine `report` deve contenere ogni file del repo che i suoi programmi importano, anche in modo
transitivo (stesso spirito di api/tests/test_dockerfile_api.py e jobs/tests/test_dockerfile_jobs.py).

Un import nuovo verso un altro pacchetto del repo, senza la riga COPY, ferma il job nell'immagine con
ModuleNotFoundError e nessun altro test se ne accorge.

Nell'immagine girano: il job `report.run` (ENTRYPOINT), il monitor (servizio Compose `monitor`, `python -m monitor.run`) e i cancelli lanciati con --entrypoint python
(i cancelli cassa e paypal)."""

from __future__ import annotations

import ast
from pathlib import Path

RADICE = Path(__file__).resolve().parents[2]
PACCHETTI_REPO = {p.name for p in RADICE.iterdir() if p.is_dir() and (p / "__init__.py").exists()}
PROGRAMMI = ["report.run", "monitor.run", "scheduler.__main__", "analytics.check_gate_cassa",
             "analytics.check_gate_paypal", "analytics.check_gate_valuta"]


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
                out |= {f"{nodo.module}.{a.name}" for a in nodo.names}   # «from pkg import modulo»
            elif nodo.level > 0:
                parti = pacchetto.split(".")[: len(pacchetto.split(".")) - nodo.level + 1]
                out.add(".".join(parti + ([nodo.module] if nodo.module else [])))
    return {m for m in out if m.split(".")[0] in PACCHETTI_REPO}


def _file_necessari(entrate: list[str]) -> set[Path]:
    """File .py del repo raggiunti dagli import, compresi gli __init__.py dei pacchetti genitori."""
    visti: set[str] = set()
    file: set[Path] = set()
    coda = list(entrate)
    while coda:
        mod = coda.pop()
        if mod in visti:
            continue
        visti.add(mod)
        parti = mod.split(".")
        for i in range(1, len(parti)):                    # i pacchetti genitori si importano per primi
            coda.append(".".join(parti[:i]))
        f = _file_di(mod)
        if f is None:
            continue
        file.add(f)
        pacchetto = mod if f.name == "__init__.py" else mod.rsplit(".", 1)[0]
        coda.extend(_import_diretti(f, pacchetto) - visti)
    return file


def _copiati() -> list[str]:
    righe = (RADICE / "worker" / "Dockerfile").read_text(encoding="utf-8").splitlines()
    return [r.split()[1].rstrip("/") for r in righe if r.startswith("COPY ")]


def test_ogni_file_importato_dai_programmi_del_report_e_nell_immagine():
    copiati = _copiati()
    mancanti = sorted(
        f.relative_to(RADICE).as_posix() for f in _file_necessari(PROGRAMMI)
        if not any(f.relative_to(RADICE).as_posix() == c or f.relative_to(RADICE).as_posix().startswith(c + "/")
                   for c in copiati)
    )
    assert not mancanti, f"importati dai programmi del report ma non copiati in worker/Dockerfile: {mancanti}"


def test_il_motore_ai_condiviso_e_raggiunto():
    # sentinella: se questa catena cambia, il test sopra va riletto
    nomi = {f.relative_to(RADICE).as_posix() for f in _file_necessari(["report.run"])}
    assert "ai/llm.py" in nomi
