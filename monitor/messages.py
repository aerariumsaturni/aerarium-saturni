"""Alert messages for the incidents that still have to be announced.

One message per alert type per cycle ("3 things broke", not three messages): opened
incidents are grouped by their `alert_type`, recovered ones go together in one
`source_recovered` message. The very first cycle ever sends one "initial state" message
(type `source_broken`) with everything that is open. Titles are plain text; the router adds
the `APP_NAME` prefix. An incident whose alert type is not registered (a typo in a provider)
goes out as `source_broken`: `notify` would otherwise raise for it at every cycle.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from core import settings
from core.i18n import format_date, t
from core.notify import Message, alert_types
from core.providers import Incident
from monitor.incidents import Transition

log = logging.getLogger(__name__)
_warned_types: set[str] = set()

# Opened incidents are announced in this order; other types follow in order of appearance.
TYPE_ORDER = ("source_broken", "consent_expiring", "manual_upload_rejected")
RECOVERED_TYPE = "source_recovered"


@dataclass
class Alert:
    """A message and the incidents it announces: after a channel received it, pass
    `opened_keys` and `closed_ids` to `monitor.incidents.mark_notified`."""
    message: Message
    opened_keys: list[str] = field(default_factory=list)
    closed_ids: list[int] = field(default_factory=list)


def _day(when, lang: str) -> str:
    return format_date(when.astimezone(ZoneInfo(settings.get("APP_TIMEZONE"))).date(), lang)


def _opened_block(incident: Incident, pending: Transition, lang: str) -> str:
    lines = [incident.title]
    if incident.key in pending.opened_at:
        lines.append(t("monitor.msg.since", lang, date=_day(pending.opened_at[incident.key], lang)))
    if incident.detail:
        lines.append(incident.detail)
    if incident.fix_steps:
        lines += ["", t("monitor.msg.how_to_fix", lang), incident.fix_steps]
    return "\n".join(lines)


def _closed_block(row: dict, lang: str) -> str:
    period = t("monitor.msg.recovered_period", lang, since=_day(row["opened_at"], lang),
               until=_day(row["closed_at"], lang))
    return f"{row['title']}\n{period}"


def _title(one_key: str, many_key: str, titles: list[str], lang: str) -> str:
    if len(titles) == 1:
        return t(one_key, lang, title=titles[0])
    return t(many_key, lang, count=len(titles))


def _url() -> str | None:
    return settings.get("APP_BASE_URL") or None


def _announced_type(incident: Incident) -> str:
    """The alert type an incident is sent as: its own when registered, else `source_broken`."""
    if incident.alert_type in {t.id for t in alert_types()}:
        return incident.alert_type
    if incident.alert_type not in _warned_types:
        _warned_types.add(incident.alert_type)
        log.warning("incident %s has the unregistered alert type %r: sent as source_broken",
                    incident.key, incident.alert_type)
    return "source_broken"


def build_alerts(pending: Transition, first_run: bool, lang: str) -> list[Alert]:
    """Messages for what is pending, each with the incidents it covers."""
    alerts: list[Alert] = []
    url = _url()
    if first_run:
        if pending.opened:
            body = "\n\n".join(_opened_block(i, pending, lang) for i in pending.opened)
            title = t("monitor.title.initial_state", lang, count=len(pending.opened))
            alerts.append(Alert(Message("source_broken", title, body, url=url),
                                opened_keys=[i.key for i in pending.opened]))
    else:
        groups: dict[str, list[Incident]] = {}
        for incident in pending.opened:
            groups.setdefault(_announced_type(incident), []).append(incident)
        order = [ty for ty in TYPE_ORDER if ty in groups] + [ty for ty in groups if ty not in TYPE_ORDER]
        for alert_type in order:
            group = groups[alert_type]
            title = _title("monitor.title.broken_one", "monitor.title.broken_many",
                           [i.title for i in group], lang)
            body = "\n\n".join(_opened_block(i, pending, lang) for i in group)
            alerts.append(Alert(Message(alert_type, title, body, url=url),
                                opened_keys=[i.key for i in group]))
    if pending.closed:
        title = _title("monitor.title.recovered_one", "monitor.title.recovered_many",
                       [row["title"] for row in pending.closed], lang)
        body = "\n\n".join(_closed_block(row, lang) for row in pending.closed)
        alerts.append(Alert(Message(RECOVERED_TYPE, title, body, url=url),
                            closed_ids=[row["id"] for row in pending.closed]))
    return alerts


def build_messages(pending: Transition, first_run: bool, lang: str) -> list[Message]:
    """The messages of `build_alerts`, without the bookkeeping."""
    return [alert.message for alert in build_alerts(pending, first_run, lang)]
