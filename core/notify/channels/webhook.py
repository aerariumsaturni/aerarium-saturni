"""Webhook channel: POST `{"type", "title", "text", "url"}` as JSON to `NOTIFY_WEBHOOK_URL`.

Works with ntfy, Home Assistant and Slack-style relays. The URL usually embeds a token,
so it is a secret."""

from __future__ import annotations

import json
import urllib.request

from core import settings
from core.notify.router import ChannelNotConfigured, register_channel
from core.notify.types import Message
from core.settings import Setting

TIMEOUT_SECONDS = 10


class WebhookChannel:
    id = "webhook"
    supports_rich = False
    settings = (Setting("NOTIFY_WEBHOOK_URL", "url", None, secret=True, group="notify:webhook"),)

    def send(self, message: Message) -> None:
        url = settings.get("NOTIFY_WEBHOOK_URL")
        if not url:
            raise ChannelNotConfigured("webhook channel not configured: NOTIFY_WEBHOOK_URL is empty")
        body = json.dumps({"type": message.type, "title": message.title, "text": message.text,
                           "url": message.url}).encode("utf-8")
        request = urllib.request.Request(url, data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
        # urlopen raises HTTPError for 4xx/5xx; anything else outside 2xx is a failure too
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError(f"webhook answered HTTP {response.status}")


register_channel(WebhookChannel())
