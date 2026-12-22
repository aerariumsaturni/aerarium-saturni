"""Redaction of error texts before they reach DB rows, logs or notifications."""

from __future__ import annotations

import logging

import pytest

from core import settings
from core.redact import install_secret_filter, redact
from core.settings import Setting


@pytest.fixture
def x_token(monkeypatch):
    settings.register(Setting("X_TOKEN", "str", None, secret=True))
    monkeypatch.setenv("X_TOKEN", "abcdef123456")
    yield "abcdef123456"
    settings._REGISTRY.pop("X_TOKEN", None)


def test_redact_digits_uuid_query():
    text = ("account 1234567890123456 session 123e4567-e89b-12d3-a456-426614174000 "
            "GET https://api.example.test/v1/statement?token=zzz&q=1 failed")
    out = redact(text)
    assert "1234567890123456" not in out
    assert "123e4567-e89b-12d3-a456-426614174000" not in out
    assert "zzz" not in out and "q=1" not in out
    assert "https://api.example.test/v1/statement?***" in out
    # short numbers (codes, years, amounts) stay readable
    assert redact("[1012] Token has expired in 2026") == "[1012] Token has expired in 2026"


def test_redact_named_values():
    out = redact('token=abc123 t=987654 Authorization: Bearer eyJhbGciOi "session_id": "s-77"')
    for leaked in ("abc123", "987654", "eyJhbGciOi", "s-77"):
        assert leaked not in out, out
    assert "token=***" in out and "Authorization: ***" in out


def test_redact_masks_registered_secret_values(x_token):
    out = redact("call failed with abcdef123456")
    assert "abcdef123456" not in out
    assert out == "call failed with ***"


def test_redact_truncates():
    out = redact("x" * 1000, max_len=50)
    assert len(out) == 50 and out.endswith("…")
    assert redact("short", max_len=50) == "short"


def test_redact_masks_before_truncating(x_token):
    # a secret straddling the cut must not leave its first half behind
    out = redact("y" * 45 + "abcdef123456", max_len=50)
    assert "abcdef" not in out


def test_redact_none():
    assert redact(None) is None
    assert redact("") == ""


def test_secret_filter_masks_log_records(x_token, caplog):
    logger = logging.getLogger("core.tests.redact")
    handler_filter = install_secret_filter(caplog.handler)
    try:
        logger.warning("upstream said %s", "bad token abcdef123456")
    finally:
        caplog.handler.removeFilter(handler_filter)
    assert "abcdef123456" not in caplog.text
    assert "bad token ***" in caplog.text


def test_fresh_process_masks_provider_and_channel_secrets():
    # a job that redacts before anything loaded the provider registry or the channels
    # must still mask IBKR_FLEX_TOKEN, NOTIFY_WEBHOOK_URL and the legacy SMTP password
    import os
    import subprocess
    import sys
    from pathlib import Path

    env = dict(os.environ, IBKR_FLEX_TOKEN="ibkr-token-0f9e8d7c",
               NOTIFY_WEBHOOK_URL="https://hooks.example.test/secret-path-77",
               REPORT_SMTP_PASSWORD="legacy-pass-5544")
    code = ("from core.redact import redact; print(redact('a ibkr-token-0f9e8d7c "
            "b https://hooks.example.test/secret-path-77 c legacy-pass-5544'))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         env=env, cwd=Path(__file__).resolve().parents[2], check=True).stdout
    for leaked in ("ibkr-token-0f9e8d7c", "secret-path-77", "legacy-pass-5544"):
        assert leaked not in out, out
