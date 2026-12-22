"""A run that skipped bank accounts exits 0 but says so: one structured stderr line
(`PROVIDER_PARTIAL ...`), without account uids, IBANs or names."""

from __future__ import annotations

import contextlib
from datetime import date

import pytest

from connectors.enablebanking import run
from connectors.enablebanking.normalize import NormalizedData
from connectors.enablebanking.tests.test_fetch_isolation import FakeClient, FakeResp, _good
from core import jobs


def test_fetch_accounts_collects_reasons_and_total():
    responses = {
        "uid-aaaa": _good("uid-aaaa"),
        "uid-bbbb": {**_good("uid-bbbb"), "balances": FakeResp(400, {})},
        "uid-cccc": {**_good("uid-cccc"), "transactions": FakeResp(429, {})},
        "uid-dddd": {**_good("uid-dddd"), "details": FakeResp(400, {})},
    }
    data = run._fetch_accounts(FakeClient(responses), list(responses))
    assert data.accounts_total == 4
    assert sorted(data.skipped_reasons) == ["HTTP 400", "HTTP 400", "HTTP 429"]


@pytest.fixture
def pipeline(monkeypatch):
    monkeypatch.setattr(run, "_load_dotenv", lambda: None)

    class Cfg:
        def dsn(self):
            return "unused"

    monkeypatch.setattr(run, "load_postgres_config", lambda: Cfg())
    monkeypatch.setattr(run, "write_normalized",
                        lambda conn, data, dialect: {"accounts": 1, "balances": 1,
                                                     "transactions": 0, "anticamera": 0})
    import psycopg

    monkeypatch.setattr(psycopg, "connect", lambda dsn: contextlib.nullcontext(object()))
    return monkeypatch


def _data(skipped: int, reasons: list[str], total: int) -> NormalizedData:
    data = NormalizedData(fetch_date=date(2026, 12, 1))
    data.accounts.append(object())
    data.skipped_accounts = skipped
    data.skipped_reasons = reasons
    data.accounts_total = total
    return data


def test_partial_run_prints_one_structured_line_and_exits_zero(pipeline, capsys):
    pipeline.setattr(run, "fetch_and_normalize",
                     lambda bank: _data(2, ["HTTP 429", "HTTP 400"], 5))
    assert run.main() == 0
    lines = [ln for ln in capsys.readouterr().err.splitlines() if jobs.PARTIAL_MARKER in ln]
    assert lines == ["PROVIDER_PARTIAL skipped=2 total=5 reasons=HTTP 400 x1, HTTP 429 x1"]


def test_clean_run_prints_no_partial_line(pipeline, capsys):
    pipeline.setattr(run, "fetch_and_normalize", lambda bank: _data(0, [], 3))
    assert run.main() == 0
    assert jobs.PARTIAL_MARKER not in capsys.readouterr().err


def test_total_failure_is_not_partial(pipeline, capsys):
    data = _data(3, ["HTTP 400"] * 3, 3)
    data.accounts.clear()
    pipeline.setattr(run, "fetch_and_normalize", lambda bank: data)
    assert run.main() == 3
    assert jobs.PARTIAL_MARKER not in capsys.readouterr().err
