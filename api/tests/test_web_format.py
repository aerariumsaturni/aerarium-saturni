"""Porta nella suite pytest i test Node della formattazione valuta del frontend
(web/tests/format.test.mjs): simbolo mai ripetuto accanto al codice,
nessuno spazio separabile in «CHF 36k». Saltato se Node non c'e' o e' troppo
vecchio per importare i .ts (serve >= 22.18)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "web"


def _node_ok() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    out = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    try:
        major, minor = (int(x) for x in out.strip().lstrip("v").split(".")[:2])
    except ValueError:
        return False
    return (major, minor) >= (22, 18)


@pytest.mark.skipif(not _node_ok(), reason="Node >= 22.18 non disponibile")
def test_formattazione_valuta_frontend():
    r = subprocess.run(
        ["node", "--test", "tests/format.test.mjs"],
        cwd=WEB, capture_output=True, text=True, timeout=60,
    )
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
