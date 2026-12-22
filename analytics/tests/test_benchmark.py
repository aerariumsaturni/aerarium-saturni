"""Test di analytics/benchmark.py — ribasamento a 100 (pannello vs benchmark).

Funzione PURA: nessun DB, nessuna rete. La matematica TWR (analytics/twr.py,
) NON è toccata: qui si ribasa una serie già calcolata.
"""

from __future__ import annotations

from datetime import date

import pytest

from analytics.benchmark import rebase_to_100

D = date  # alias breve


def test_rebase_first_point_is_100():
    serie = [(D(2026, 1, 2), 50.0), (D(2026, 1, 3), 55.0), (D(2026, 1, 4), 45.0)]
    out = rebase_to_100(serie, start=D(2026, 1, 1))
    assert out[0] == (D(2026, 1, 2), 100.0)
    assert out[1][1] == pytest.approx(110.0)
    assert out[2][1] == pytest.approx(90.0)


def test_rebase_uses_first_point_on_or_after_start():
    """La base è il PRIMO punto disponibile >= inizio range, per OGNI serie:
    una serie che parte dopo (es. benchmark dal 2025-01, portafoglio da giugno)
    si ribasa sul suo primo punto utile, non su una data che non ha."""
    serie = [(D(2026, 1, 2), 200.0), (D(2026, 2, 2), 220.0), (D(2026, 3, 2), 231.0)]
    out = rebase_to_100(serie, start=D(2026, 2, 1))
    assert out == [(D(2026, 2, 2), 100.0), (D(2026, 3, 2), 105.0)]


def test_rebase_truncates_at_end():
    """I punti oltre `end` (es. benchmark più fresco dell'ultimo NAV) si scartano
    per confrontare curve sulla stessa finestra."""
    serie = [(D(2026, 1, 2), 100.0), (D(2026, 1, 3), 101.0), (D(2026, 1, 4), 102.0)]
    out = rebase_to_100(serie, start=D(2026, 1, 1), end=D(2026, 1, 3))
    assert [d for d, _ in out] == [D(2026, 1, 2), D(2026, 1, 3)]


def test_rebase_empty_window_returns_empty():
    serie = [(D(2026, 1, 2), 100.0)]
    assert rebase_to_100(serie, start=D(2026, 2, 1)) == []
    assert rebase_to_100([], start=D(2026, 1, 1)) == []


def test_rebase_sorts_unordered_input():
    serie = [(D(2026, 1, 4), 120.0), (D(2026, 1, 2), 100.0), (D(2026, 1, 3), 110.0)]
    out = rebase_to_100(serie, start=D(2026, 1, 1))
    assert [d for d, _ in out] == [D(2026, 1, 2), D(2026, 1, 3), D(2026, 1, 4)]
    assert [v for _, v in out] == pytest.approx([100.0, 110.0, 120.0])


def test_rebase_works_on_twr_index_scale():
    """L'indice TWR parte da 1.0: il ribasamento non dipende dalla scala."""
    serie = [(D(2026, 1, 2), 1.0), (D(2026, 1, 3), 1.25)]
    out = rebase_to_100(serie, start=D(2026, 1, 1))
    assert out[0][1] == 100.0
    assert abs(out[1][1] - 125.0) < 1e-9
