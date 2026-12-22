"""Notification router, alert types, email and webhook channels."""

from __future__ import annotations

import json
import logging
import smtplib
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from core import settings
from core.notify import DeliveryError, Message, alert_types, notify, register_channel, router
from core.notify.channels import email as email_channel
from core.notify.channels.webhook import WebhookChannel


class FakeChannel:
    def __init__(self, cid: str, rich: bool = True, error: Exception | None = None):
        self.id = cid
        self.supports_rich = rich
        self.error = error
        self.sent: list[Message] = []

    def send(self, message: Message) -> None:
        if self.error is not None:
            raise self.error
        self.sent.append(message)


@pytest.fixture
def channels(monkeypatch):
    """Private channel registry with fake channels; returns a factory."""
    monkeypatch.setattr(router, "_CHANNELS", dict(router._CHANNELS))
    monkeypatch.setenv("APP_NAME", "Testname")
    monkeypatch.delenv("APP_LANGUAGE", raising=False)

    def _make(*fakes: FakeChannel) -> None:
        for fake in fakes:
            router._CHANNELS[fake.id] = fake
    return _make


def test_alert_types_registered_with_settings():
    ids = {t.id for t in alert_types()}
    assert ids == {"source_broken", "source_recovered", "consent_expiring",
                   "manual_upload_rejected", "monthly_report",
                   "monthly_report_manual_banner", "monthly_report_resend"}
    by_id = {t.id: t for t in alert_types()}
    assert by_id["monthly_report"].rich and by_id["monthly_report_resend"].rich
    assert by_id["monthly_report_manual_banner"].default_channels == ()
    assert settings.get("NOTIFY_SOURCE_BROKEN_ENABLED") is True
    assert settings.get("NOTIFY_SOURCE_BROKEN_CHANNELS") == ["email"]
    assert settings.get("NOTIFY_MONTHLY_REPORT_MANUAL_BANNER_ENABLED") is True


def test_disabled_type_sends_nothing(channels, monkeypatch):
    fake = FakeChannel("fake")
    channels(fake)
    monkeypatch.setenv("NOTIFY_SOURCE_BROKEN_ENABLED", "false")
    monkeypatch.setenv("NOTIFY_SOURCE_BROKEN_CHANNELS", "fake")
    assert notify(Message("source_broken", "IBKR is down", "details")) == []
    assert fake.sent == []


def test_routes_to_configured_channels(channels, monkeypatch):
    a, b, c = FakeChannel("fake_a"), FakeChannel("fake_b"), FakeChannel("fake_c")
    channels(a, b, c)
    monkeypatch.setenv("NOTIFY_SOURCE_RECOVERED_CHANNELS", "fake_a, fake_b")
    delivered = notify(Message("source_recovered", "IBKR is back", "details"))
    assert delivered == ["fake_a", "fake_b"]
    assert c.sent == []
    assert a.sent[0].title == "Testname — IBKR is back"
    assert a.sent[0].text == "details"


def test_rich_message_on_plain_channel_gets_text_and_url(channels, monkeypatch):
    rich, plain = FakeChannel("fake_rich", rich=True), FakeChannel("fake_plain", rich=False)
    channels(rich, plain)
    monkeypatch.setenv("NOTIFY_MONTHLY_REPORT_CHANNELS", "fake_rich,fake_plain")
    msg = Message("monthly_report", "Summary", "short text", html="<p>full</p>",
                  url="http://localhost:3000")
    notify(msg)
    assert rich.sent[0].html == "<p>full</p>"
    assert plain.sent[0].html is None
    assert plain.sent[0].text == "short text"
    assert plain.sent[0].url == "http://localhost:3000"


def test_title_prefix_added_once_with_default_name(channels, monkeypatch):
    fake = FakeChannel("fake")
    channels(fake)
    monkeypatch.delenv("APP_NAME", raising=False)
    monkeypatch.setenv("NOTIFY_SOURCE_RECOVERED_CHANNELS", "fake")
    notify(Message("source_recovered", "Aerarium Saturni — IBKR is back", "details"))
    notify(Message("source_recovered", "IBKR is back", "details"))
    assert [m.title for m in fake.sent] == [
        "Aerarium Saturni — IBKR is back",
        "Aerarium Saturni — IBKR is back"]


def test_one_failing_channel_does_not_block_others(channels, monkeypatch):
    broken = FakeChannel("fake_broken", error=smtplib.SMTPException("smtp down"))
    ok = FakeChannel("fake_ok")
    channels(broken, ok)
    monkeypatch.setenv("NOTIFY_SOURCE_BROKEN_CHANNELS", "fake_broken,fake_ok,nope")
    with pytest.raises(DeliveryError) as err:
        notify(Message("source_broken", "t", "x"))
    assert err.value.delivered == ["fake_ok"]
    assert set(err.value.failed) == {"fake_broken", "nope"}
    assert "smtp down" in err.value.failed["fake_broken"]
    assert len(ok.sent) == 1


def test_errors_are_redacted(channels, monkeypatch):
    settings.register(settings.Setting("X_NOTIFY_SECRET", "str", None, secret=True))
    monkeypatch.setenv("X_NOTIFY_SECRET", "hunter2-secret-value")
    try:
        broken = FakeChannel("fake_broken", error=RuntimeError(
            "POST https://hooks.example.test/x?key=zzz failed: hunter2-secret-value"))
        channels(broken)
        monkeypatch.setenv("NOTIFY_SOURCE_BROKEN_CHANNELS", "fake_broken")
        with pytest.raises(DeliveryError) as err:
            notify(Message("source_broken", "t", "x"))
        reason = err.value.failed["fake_broken"]
        assert "hunter2-secret-value" not in reason and "zzz" not in reason
        assert "hunter2-secret-value" not in str(err.value)
    finally:
        settings._REGISTRY.pop("X_NOTIFY_SECRET", None)


def test_unknown_type_rejected():
    with pytest.raises(KeyError):
        notify(Message("no_such_type", "t", "x"))


def test_register_channel_registers_its_settings(channels):
    class WithSettings(FakeChannel):
        settings = (settings.Setting("X_CHANNEL_HOST", "str", None, group="notify:x"),)
    try:
        register_channel(WithSettings("fake_with_settings"))
        assert "X_CHANNEL_HOST" in {s.key for s in settings.all_settings()}
    finally:
        settings._REGISTRY.pop("X_CHANNEL_HOST", None)


# ------------------------------------------------------------------ email channel

EMAIL_KEYS = ("HOST", "PORT", "USER", "PASSWORD", "STARTTLS")


class FakeSMTP:
    instances: list["FakeSMTP"] = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.starttls_called = False
        self.login_args = None
        self.messages = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self, context=None):
        self.starttls_called = True

    def login(self, user, password):
        self.login_args = (user, password)

    def send_message(self, msg):
        self.messages.append(msg)


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.instances = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    for k in EMAIL_KEYS:
        monkeypatch.delenv(f"NOTIFY_EMAIL_SMTP_{k}", raising=False)
        monkeypatch.delenv(f"REPORT_SMTP_{k}", raising=False)
    for k in ("FROM", "TO"):
        monkeypatch.delenv(f"NOTIFY_EMAIL_{k}", raising=False)
        monkeypatch.delenv(f"REPORT_EMAIL_{k}", raising=False)
    monkeypatch.setattr(email_channel, "_WARNED", set())
    return FakeSMTP


def test_email_sends_text_and_html(smtp, monkeypatch):
    monkeypatch.setenv("NOTIFY_EMAIL_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("NOTIFY_EMAIL_FROM", "from@example.com")
    monkeypatch.setenv("NOTIFY_EMAIL_TO", "to@example.com")
    email_channel.EmailChannel().send(Message("monthly_report", "Subject", "plain body",
                                              html="<p>MARK-42</p>", url="http://x.test"))
    client = smtp.instances[0]
    assert (client.host, client.port, client.starttls_called) == ("smtp.example.test", 587, True)
    msg = client.messages[0]
    assert msg["Subject"] == "Subject" and msg["To"] == "to@example.com"
    assert "MARK-42" in msg.get_body(preferencelist=("html",)).get_content()
    plain = msg.get_body(preferencelist=("plain",)).get_content()
    assert "plain body" in plain and "http://x.test" in plain


def test_email_legacy_report_keys_still_work(smtp, monkeypatch, caplog):
    monkeypatch.setenv("REPORT_SMTP_HOST", "legacy.example.test")
    monkeypatch.setenv("REPORT_SMTP_PORT", "1025")
    monkeypatch.setenv("REPORT_SMTP_STARTTLS", "false")
    monkeypatch.setenv("REPORT_SMTP_USER", "legacy-user")
    monkeypatch.setenv("REPORT_SMTP_PASSWORD", "legacy-pass")
    monkeypatch.setenv("REPORT_EMAIL_FROM", "old-from@example.com")
    monkeypatch.setenv("REPORT_EMAIL_TO", "old-to@example.com")
    monkeypatch.setenv("NOTIFY_EMAIL_TO", "new-to@example.com")  # new key wins
    with caplog.at_level(logging.WARNING):
        email_channel.EmailChannel().send(Message("source_broken", "t", "x"))
        email_channel.EmailChannel().send(Message("source_broken", "t", "x"))
    client = smtp.instances[0]
    assert (client.host, client.port, client.starttls_called) == ("legacy.example.test", 1025, False)
    assert client.login_args == ("legacy-user", "legacy-pass")
    assert client.messages[0]["To"] == "new-to@example.com"
    assert client.messages[0]["From"] == "old-from@example.com"
    deprecations = [r for r in caplog.records if "REPORT_SMTP_HOST" in r.getMessage()]
    assert len(deprecations) == 1                     # once per process
    assert "legacy-pass" not in caplog.text


def test_email_missing_config_names_the_key(smtp):
    with pytest.raises(RuntimeError, match="NOTIFY_EMAIL_SMTP_HOST"):
        email_channel.EmailChannel().send(Message("source_broken", "t", "x"))
    assert smtp.instances == []


# ---------------------------------------------------------------- webhook channel

class _Handler(BaseHTTPRequestHandler):
    status = 200
    received: list[dict] = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        _Handler.received.append({"body": json.loads(self.rfile.read(length).decode("utf-8")),
                                  "content_type": self.headers.get("Content-Type")})
        self.send_response(_Handler.status)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def hook_server(monkeypatch):
    _Handler.received = []
    _Handler.status = 200
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("NOTIFY_WEBHOOK_URL", f"http://127.0.0.1:{server.server_port}/hook")
    yield _Handler
    server.shutdown()
    server.server_close()


def test_webhook_posts_json_and_fails_on_500(hook_server):
    channel = WebhookChannel()
    channel.send(Message("source_broken", "Example — IBKR", "token expired", html="<p>x</p>",
                         url="http://localhost:3000"))
    assert hook_server.received[0]["body"] == {
        "type": "source_broken", "title": "Example — IBKR", "text": "token expired",
        "url": "http://localhost:3000"}
    assert hook_server.received[0]["content_type"] == "application/json"
    hook_server.status = 500
    with pytest.raises(Exception):
        channel.send(Message("source_broken", "t", "x"))


def test_webhook_without_url_fails(monkeypatch):
    monkeypatch.delenv("NOTIFY_WEBHOOK_URL", raising=False)
    with pytest.raises(RuntimeError, match="NOTIFY_WEBHOOK_URL"):
        WebhookChannel().send(Message("source_broken", "t", "x"))


def test_importing_core_notify_registers_builtin_channels():
    # fresh interpreter: only `import core.notify`, as report.run and the monitor do
    import subprocess
    import sys
    from pathlib import Path

    code = ("import core.notify as n; from core import settings; "
            "print(sorted(n.available_channels())); "
            "print('NOTIFY_WEBHOOK_URL' in {s.key for s in settings.all_settings()})")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         cwd=Path(__file__).resolve().parents[3], check=True).stdout.split("\n")
    assert out[0] == "['email', 'webhook']"
    assert out[1] == "True"
