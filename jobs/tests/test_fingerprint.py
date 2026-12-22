# Test del fingerprint dei sorgenti (guard di diagnosticabilità).
#
# Un job che gira con un'immagine Docker stantia ripresenta difetti gia' corretti, e dai
# log non si capisce perche'. Il fingerprint loggato all'avvio rende il drift
# immagine/repo visibile confrontando il log del job col repo
# (`python jobs/run_ingestion.py --fingerprint`).
#
# run_ingestion.py NON è un package (vive in /app nel container, in jobs/ nel repo):
# si importa via importlib dal path del file, come farebbe l'interprete.
from __future__ import annotations

import importlib.util
from pathlib import Path

_MODULE_PATH = Path(__file__).resolve().parent.parent / "run_ingestion.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("run_ingestion", _MODULE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fake_tree(tmp_path: Path) -> Path:
    """Crea un mini-albero `connectors/` con sorgenti .py e rumore da ignorare."""
    d = tmp_path / "connectors"
    (d / "enablebanking").mkdir(parents=True)
    (d / "enablebanking" / "normalize.py").write_text("A = 1\n")
    (d / "run.py").write_text("print('x')\n")
    # rumore che NON deve influire: bytecode, file non-.py e TEST.
    # I test vanno esclusi perché .dockerignore li tiene fuori dall'immagine
    # (`**/tests`): se entrassero nel calcolo, host e container darebbero
    # fingerprint diversi anche a codice runtime identico.
    (d / "enablebanking" / "__pycache__").mkdir()
    (d / "enablebanking" / "__pycache__" / "normalize.cpython-313.pyc").write_bytes(b"\x00")
    (d / "enablebanking" / "tests").mkdir()
    (d / "enablebanking" / "tests" / "test_normalize.py").write_text("def test(): ...\n")
    (d / "STATO.md").write_text("nota\n")
    return d


def test_fingerprint_stabile_e_esadecimale(tmp_path):
    mod = _load_module()
    d = _fake_tree(tmp_path)
    fp1 = mod.source_fingerprint(d)
    fp2 = mod.source_fingerprint(d)
    assert fp1 == fp2, "il fingerprint deve essere deterministico"
    assert len(fp1) == 12 and all(c in "0123456789abcdef" for c in fp1)


def test_fingerprint_cambia_se_cambia_un_sorgente(tmp_path):
    """Codice diverso => fingerprint diverso."""
    mod = _load_module()
    d = _fake_tree(tmp_path)
    prima = mod.source_fingerprint(d)
    # simula un parser aggiunto dopo la build dell'immagine
    (d / "enablebanking" / "normalize.py").write_text("A = 1\n\ndef _parse(): ...\n")
    dopo = mod.source_fingerprint(d)
    assert prima != dopo


def test_fingerprint_ignora_bytecode_test_e_non_py(tmp_path):
    mod = _load_module()
    d = _fake_tree(tmp_path)
    prima = mod.source_fingerprint(d)
    # bytecode rigenerato, test modificati e file di stato non cambiano il fingerprint
    (d / "enablebanking" / "__pycache__" / "normalize.cpython-313.pyc").write_bytes(b"\xff\xff")
    (d / "enablebanking" / "tests" / "test_normalize.py").write_text("def test2(): ...\n")
    (d / "STATO.md").write_text("nota cambiata\n")
    assert mod.source_fingerprint(d) == prima


def test_fingerprint_autodiscovery_nel_repo():
    """Senza argomento trova connectors/ accanto o sopra lo script (repo e container)."""
    mod = _load_module()
    fp = mod.source_fingerprint()
    assert fp != "non-disponibile"
    assert len(fp) == 12


def test_fingerprint_degrada_pulito_se_manca_la_dir(tmp_path):
    """Il fingerprint è diagnostica: non deve MAI far fallire l'ingestione."""
    mod = _load_module()
    fp = mod.source_fingerprint(tmp_path / "inesistente")
    assert fp == "non-disponibile"
