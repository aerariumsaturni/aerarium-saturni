"""Fixture condivise per i test del connettore IBKR."""

from __future__ import annotations

from pathlib import Path

import pytest

# Path della fixture XML verificata (sample sintetico, non export reale).
SAMPLE_XML_PATH = Path(__file__).resolve().parent / "fixtures" / "ibkr_flex_sample.xml"


@pytest.fixture()
def sample_xml() -> str:
    """Contenuto della fixture FlexQueryResponse di esempio."""
    return SAMPLE_XML_PATH.read_text(encoding="utf-8")
