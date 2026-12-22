"""When a run asked by the user may call the banks. One function for the settings page, which
shows the time, and for the scheduler, which asks again just before the run.

The rule for one bank is `connectors.enablebanking.quota.next_manual`. Here is what it needs to
know: which banks a request would call and when the daily ingest will call them next."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from core import overrides, providers, settings
from core.i18n import format_date, t
from core.state import _aware, _ph, table_exists
from scheduler.cron import CronError, parse
from scheduler.jobs import JOBS, schedule_of

PROVIDER = "enablebanking"
# The schedule itself uses every update the banks allow: there is no time to promise.
NEVER = datetime.max.replace(tzinfo=timezone.utc)
_HORIZON = timedelta(days=8)        # a week, so that every weekday is seen


def _ingested(provider_id: str) -> bool:
    """Whether a full ingest runs this provider."""
    try:
        enabled = settings.get(providers.get_provider(provider_id).enabled_setting)
        return enabled and provider_id not in settings.get("INGESTION_SKIP")
    except ValueError:         # a value in `.env` that is not valid: the ingest does not run
        return False


def _zone() -> ZoneInfo:
    try:
        return ZoneInfo(settings.get("APP_TIMEZONE"))
    except ValueError:
        return ZoneInfo("UTC")


def next_ingest(conn: Any, now: datetime, provider_id: str = PROVIDER) -> datetime | None:
    """When the daily ingest will next run this provider; `now` if a run is owed (it starts
    within a minute); None if it never will."""
    job = JOBS["ingest"]
    expression = schedule_of(job)
    if not expression or not _ingested(provider_id):
        return None
    try:
        cron = parse(expression)
    except CronError:           # the scheduler ignores it too
        return None
    local = now.astimezone(_zone())
    if _owed(conn, job, cron, local):
        return now
    return cron.next(local)


@dataclass(frozen=True)
class Schedule:
    """`next`: the next run that calls the banks (None: never). `room`: the first one followed by
    a gap long enough for an update by hand; `NEVER` when runs are too close all week."""
    next: datetime | None
    room: datetime | None


def schedule(conn: Any, now: datetime) -> Schedule:
    from connectors.enablebanking.quota import WINDOW

    first = next_ingest(conn, now)
    if first is None:
        return Schedule(None, None)
    cron = parse(schedule_of(JOBS["ingest"]))
    run = first.astimezone(_zone())
    end = run + _HORIZON
    while run is not None and run <= end:
        after = cron.next(run)
        if after is None or after - run >= WINDOW:
            return Schedule(first, run)
        # a gap this long can only start at the last run of a day
        last = cron.previous(run.replace(hour=23, minute=59))
        run = last if last is not None and last > run else after
    return Schedule(first, NEVER)


def when_available(conn: Any, called: list[str], now: datetime, plan: Schedule) -> datetime | None:
    """None if all the banks `called` have room for an update now, else when, or `NEVER`."""
    from connectors.enablebanking import quota

    times = [quota.next_manual(conn, bank, now, plan.next) for bank in called]
    latest = max((when for when in times if when is not None), default=None)
    if latest is not None and plan.next is not None and latest >= plan.next:
        return max(latest, plan.room)       # not after the next run, if another follows closely
    return latest


def _owed(conn: Any, job: Any, cron: Any, local: datetime) -> bool:
    from scheduler.loop import due       # it imports the requests, which import this module

    if not table_exists(conn, "scheduler_state"):
        return False
    row = conn.execute(f"SELECT last_started_at FROM scheduler_state WHERE job = {_ph(conn)}",
                       (job.name,)).fetchone()
    changes = [c for c in map(overrides.changed_at, (job.setting, "APP_TIMEZONE")) if c]
    return due(local, _aware(row[0]) if row else None, cron, max(changes, default=None))


def _session() -> dict:
    """The consents, from the file every run reads (`run.STATE_FILE`)."""
    from connectors.enablebanking import consenso

    state = consenso.carica(consenso.STATE_FILE)
    if not isinstance(state, dict):
        raise ValueError("the bank session file is not valid")
    return state


def banks_called(job: str, params: dict) -> list[str]:
    """Slugs of the banks the request would call."""
    from connectors.enablebanking import banks

    if job == "ingest-bank":
        return [params["bank"]]
    if job == "ingest-provider" and params["provider"] != PROVIDER:
        return []
    return banks.active(_session()) if _ingested(PROVIDER) else []


def available_at(conn: Any, job: str, params: dict, now: datetime) -> datetime | None:
    """None if the request may run now, else when every bank it calls will have room, or `NEVER`."""
    called = banks_called(job, params)
    return when_available(conn, called, now, schedule(conn, now)) if called else None


def format_time(when: datetime, lang: str | None = None) -> str:
    """Day and time in `APP_TIMEZONE`, as in `Dec 23, 2026 07:00`."""
    local = when.astimezone(_zone())
    return f"{format_date(local.date(), lang)} {local:%H:%M}"


def refusal(conn: Any, job: str, params: dict, now: datetime) -> str | None:
    """The scheduler's check before a run: a text for the user, or None to go on."""
    if job == "ingest-bank":
        from connectors.enablebanking import banks

        state = _session()
        if params["bank"] in {banks.slugs(state)[n] for n in banks.switched_off(state) if n}:
            return t("scheduler.request.source_off")
    when = available_at(conn, job, params, now)
    if when == NEVER:
        return t("scheduler.request.no_room")
    return None if when is None else t("scheduler.request.over_quota", when=format_time(when))
