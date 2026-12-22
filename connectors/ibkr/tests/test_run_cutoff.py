"""Il run giornaliero scarta le righe pre-cutoff (immutabilità storico)."""
from __future__ import annotations

from datetime import date

from connectors.ibkr.run import normalize_for_live

# XML con DUE snapshot: uno pre-cutoff (2025-12-31) e uno post (2026-01-02).
MIXED_XML = """<FlexQueryResponse>
  <FlexStatements count="1">
    <FlexStatement accountId="U1234567" fromDate="20251231" toDate="20260102">
      <EquitySummaryInBase>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="EUR"
          reportDate="20251231" cash="100" stock="900" total="1000"/>
        <EquitySummaryByReportDateInBase accountId="U1234567" currency="EUR"
          reportDate="20260102" cash="110" stock="900" total="1010"/>
      </EquitySummaryInBase>
    </FlexStatement>
  </FlexStatements>
</FlexQueryResponse>"""


def test_normalize_for_live_drops_pre_cutoff():
    data = normalize_for_live(MIXED_XML)
    dates = [s.snapshot_date for s in data.snapshots]
    assert date(2026, 1, 2) in dates
    assert date(2025, 12, 31) not in dates
    assert all(d >= date(2026, 1, 1) for d in dates)
