"""The test notification: it goes to one channel, and tells what really happened without a
secret, an address or a password in the text. Every value is invented."""

from __future__ import annotations

import smtplib
import socket
import ssl
import urllib.error

import pytest

from core import notify
from core.notify import selftest
from core.notify.router import ChannelNotConfigured

PASSWORD = "hunter2-very-secret"
URL = "https://hooks.example.test/x/TOKEN-abc123"


class Fake:
    id = "fake"
    supports_rich = False

    def __init__(self, error=None):
        self.error, self.got = error, []

    def send(self, message):
        self.got.append(message)
        if self.error:
            raise self.error


@pytest.fixture
def channel(monkeypatch):
    fake = Fake()
    monkeypatch.setattr(notify, "available_channels", lambda: {"fake": fake})
    monkeypatch.setattr("core.notify.selftest.available_channels", lambda: {"fake": fake},
                        raising=False)
    return fake


def test_success_says_the_server_accepted_it(channel):
    status, text, technical = selftest.send_test("fake")
    assert status == "ok" and "accepted" in text and technical == ""
    assert len(channel.got) == 1 and channel.got[0].type == "test"


def test_it_is_sent_to_that_channel_even_when_no_alert_is_routed_to_it(channel, monkeypatch):
    monkeypatch.setenv("NOTIFY_SOURCE_BROKEN_ENABLED", "false")
    assert selftest.send_test("fake")[0] == "ok"


@pytest.mark.parametrize("error, reason, technical", [
    (smtplib.SMTPAuthenticationError(535, f"bad login for {PASSWORD}".encode()), "auth",
     "SMTPAuthenticationError 535"),
    (smtplib.SMTPRecipientsRefused({f"x@{PASSWORD}.test": (550, b"no")}), "address",
     "SMTPRecipientsRefused"),
    (socket.gaierror(8, f"unknown host {PASSWORD}.test"), "unknown_host", "gaierror"),
    (ConnectionRefusedError(f"refused {PASSWORD}"), "unreachable", "ConnectionRefusedError"),
    (TimeoutError(f"slow {PASSWORD}"), "timeout", "TimeoutError"),
    (ssl.SSLError(f"certificate {PASSWORD}"), "tls", "SSLError"),
    (urllib.error.HTTPError(URL, 404, f"Not Found {PASSWORD}", None, None), "http", "HTTPError 404"),
    (ChannelNotConfigured(f"missing {PASSWORD}"), "not_configured", "ChannelNotConfigured"),
    (RuntimeError(f"surprise {PASSWORD} {URL}"), "other", "RuntimeError"),
])
def test_the_real_reason_is_told_and_no_secret_leaves(monkeypatch, error, reason, technical):
    fake = Fake(error)
    monkeypatch.setattr("core.notify.selftest.available_channels", lambda: {"fake": fake},
                        raising=False)
    status, text, tech = selftest.send_test("fake")
    assert status == "failed" and tech == technical
    assert text and "{" not in text
    for secret in (PASSWORD, "TOKEN-abc123", "hooks.example.test"):
        assert secret not in text + tech, secret
    assert reason in selftest.REASONS
    assert text == selftest.explain(reason, 404 if reason == "http" else None, "en")


def test_every_reason_has_a_text_in_both_languages():
    from core.i18n import t

    for reason in selftest.REASONS:
        for lang in ("en", "it"):
            key = f"notify.test.{reason}"
            assert t(key, lang, status=404) != key, (reason, lang)
    assert t("notify.test.ok", "it") != "notify.test.ok"


def test_an_unknown_channel_is_refused(channel):
    assert selftest.send_test("nope")[0] == "refused"


@pytest.mark.parametrize("lang, mail_word", [("en", "spam"), ("it", "indesiderata")])
def test_each_channel_speaks_of_itself(lang, mail_word):
    """A webhook has no spam folder and no port field."""
    assert mail_word in selftest.explain("ok", None, lang, "email")
    webhook = selftest.explain("ok", None, lang, "webhook")
    assert mail_word not in webhook and webhook != "notify.test.ok.webhook"
    for reason in ("unreachable", "timeout", "tls"):
        text = selftest.explain(reason, None, lang, "webhook")
        assert text != selftest.explain(reason, None, lang, "email")
        assert ("port" if lang == "en" else "la porta") not in text
    # a channel with no words of its own gets the general ones
    assert mail_word not in selftest.explain("ok", None, lang, "carrier_pigeon")
