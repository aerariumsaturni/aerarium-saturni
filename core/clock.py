"""Which day it is, in the time zone of the application.

The containers run in UTC: around midnight `date.today()` is another day (and on the first or
the last of a month another month) than the one the owner and the dashboard see. Everything
that asks for "today" asks here.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from core import settings


def today(now: datetime | None = None) -> date:
    """The current day in `APP_TIMEZONE`; UTC when the setting is not a valid zone."""
    moment = now or datetime.now(timezone.utc)
    try:
        return moment.astimezone(ZoneInfo(settings.get("APP_TIMEZONE"))).date()
    except ValueError:
        return moment.astimezone(timezone.utc).date()
