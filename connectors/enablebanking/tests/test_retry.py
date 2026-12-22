"""A temporary error on the bank's side is retried once, at the end of the run."""

from __future__ import annotations

import httpx
import pytest

from connectors.enablebanking import run
from connectors.enablebanking.tests.test_fetch_isolation import FakeClient, FakeResp, _good


class SequenceClient(FakeClient):
    """Like FakeClient, but an endpoint may hold a list of answers, used one per call."""

    def get(self, path: str, params=None):
        answer = super().get(path, params)
        if isinstance(answer, list):
            return answer.pop(0) if len(answer) > 1 else answer[0]
        return answer


@pytest.fixture
def waits(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(run.time, "sleep", calls.append)
    return calls


def _error(status: int, code) -> FakeResp:
    return FakeResp(status, {"message": "Account of Mario Rossi", "code": status, "error": code})


def test_a_temporary_error_is_retried_after_the_other_accounts(waits):
    ok = _good("a")
    client = SequenceClient({"a": {**ok, "details": [_error(400, "ASPSP_ERROR"), ok["details"]]},
                             "b": _good("b")})
    data = run._fetch_accounts(client, ["a", "b"])
    assert {a.identification_hash for a in data.accounts} == {"h-a", "h-b"}
    assert data.skipped_accounts == 0 and data.skipped_reasons == []
    assert waits == [run.RETRY_WAIT_SECONDS]


def test_a_second_failure_skips_the_account_with_its_code(waits):
    client = SequenceClient({"a": {**_good("a"), "details": _error(400, "ASPSP_ERROR")}})
    data = run._fetch_accounts(client, ["a"])
    assert data.skipped_accounts == 1 and data.skipped_reasons == ["HTTP 400 ASPSP_ERROR"]
    assert len(client.calls) == 2 and len(waits) == 1


@pytest.mark.parametrize("status, code", [(429, "ASPSP_RATE_LIMIT_EXCEEDED"),
                                          (401, "EXPIRED_SESSION"), (400, None)])
def test_quota_and_permanent_errors_are_not_retried(waits, status, code):
    client = SequenceClient({"a": {**_good("a"), "details": _error(status, code)}})
    data = run._fetch_accounts(client, ["a"])
    assert data.skipped_accounts == 1 and len(client.calls) == 1 and waits == []


@pytest.mark.parametrize("code", ["Mario Rossi", "ACCOUNT 12345", {"a": 1}, 5])
def test_only_a_plain_code_reaches_the_reason(waits, code):
    client = SequenceClient({"a": {**_good("a"), "details": _error(400, code)}})
    assert run._fetch_accounts(client, ["a"]).skipped_reasons == ["HTTP 400"]


@pytest.mark.parametrize("error", [httpx.ReadTimeout("https://x/uid-a Mario"), httpx.ConnectError("x")])
def test_a_bank_that_does_not_answer_loses_only_its_own_accounts(waits, monkeypatch, error, caplog):
    client = SequenceClient({"a": {**_good("a"), "transactions": error}, "b": _good("b")})
    plain = client.get
    calls = []

    def get(path, params=None):
        answer = plain(path, params)
        calls.append(path)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(client, "get", get)
    data = run._fetch_accounts(client, ["a", "b"])
    assert {a.identification_hash for a in data.accounts} == {"h-b"}
    assert data.skipped_reasons == ["no answer"] and waits == [run.RETRY_WAIT_SECONDS]
    assert sum("/a/details" in c for c in calls) == 2                  # retried once
    assert "Mario" not in caplog.text and "uid-a" not in caplog.text
