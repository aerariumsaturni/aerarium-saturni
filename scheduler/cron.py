"""A small 5-field cron parser: `minute hour day-of-month month day-of-week`.

Syntax per field: `*`, a number, a list `a,b`, a range `a-b`, and steps `*/n`, `a-b/n`, `a/n`.
Day of week is 0-7 (0 and 7 are Sunday). As in cron, when both day-of-month and day-of-week are
restricted a day matches if either does.

Times are wall-clock times of the time zone of the datetime you pass in. Around a DST change
the rules are:
- a wall time that happens twice (clocks go back) matches only its first pass, so a job is
  never owed twice for one occurrence;
- a wall time that does not exist (clocks go forward) does not match that day.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from core.i18n import t

# Longest gap between two occurrences we look across: 29 February needs up to 8 years.
_HORIZON_DAYS = 366 * 8 + 3

_FIELDS = (  # (i18n name, low, high)
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day", 1, 31),
    ("month", 1, 12),
    ("weekday", 0, 7),
)


class CronError(ValueError):
    """An invalid cron expression; the message is translated and names the field."""


def _field(expr: str, text: str, index: int) -> tuple[frozenset[int], bool]:
    name, low, high = _FIELDS[index]
    label = t(f"scheduler.field.{name}")
    values: set[int] = set()
    for part in text.split(","):
        body, sep, step_text = part.partition("/")
        step = 1
        if sep:
            if not step_text.isdigit() or int(step_text) == 0:
                raise CronError(t("scheduler.err.step", expr=expr, field=label, part=part))
            step = int(step_text)
        if body == "*":
            start, end = low, high
        else:
            lo_text, dash, hi_text = body.partition("-")
            if not lo_text.isdigit() or (dash and not hi_text.isdigit()):
                raise CronError(t("scheduler.err.value", expr=expr, field=label, part=part))
            start = int(lo_text)
            end = int(hi_text) if dash else (high if sep else start)
            if not low <= start <= high or not low <= end <= high:
                raise CronError(t("scheduler.err.range", expr=expr, field=label, part=part,
                                  low=low, high=high))
            if start > end:
                raise CronError(t("scheduler.err.order", expr=expr, field=label, part=part))
        values.update(range(start, end + 1, step))
    if index == 4:  # 7 is Sunday too
        values = {v % 7 for v in values}
    return frozenset(values), text.startswith("*")


@dataclass(frozen=True)
class Cron:
    expr: str
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 = Sunday
    days_star: bool
    weekdays_star: bool

    def _day_matches(self, day: date) -> bool:
        if day.month not in self.months:
            return False
        in_month = day.day in self.days
        in_week = (day.isoweekday() % 7) in self.weekdays
        if not self.days_star and not self.weekdays_star:
            return in_month or in_week
        return in_month and in_week

    def _at(self, day: date, hour: int, minute: int, tz) -> datetime | None:
        """The wall time on `day` as an aware datetime, or None if it does not exist."""
        candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
        back = candidate.astimezone(timezone.utc).astimezone(tz)
        if back.replace(tzinfo=None) != candidate.replace(tzinfo=None):
            return None
        return candidate  # fold=0: the first pass of a repeated time

    def matches(self, dt: datetime) -> bool:
        """True if `dt` falls on a scheduled minute (seconds are ignored)."""
        if dt.tzinfo is not None and dt.fold:
            # the second pass of a repeated wall time is not an occurrence
            first = dt.replace(fold=0)
            if first.utcoffset() != dt.utcoffset():
                return False
        return (dt.minute in self.minutes and dt.hour in self.hours
                and self._day_matches(dt.date()))

    def previous(self, dt: datetime) -> datetime | None:
        """The latest scheduled minute at or before `dt`, or None if there is none within reach."""
        tz = dt.tzinfo
        end = dt.replace(second=0, microsecond=0)
        day = dt.date()
        for _ in range(_HORIZON_DAYS):
            if self._day_matches(day):
                for hour in sorted(self.hours, reverse=True):
                    for minute in sorted(self.minutes, reverse=True):
                        cand = self._at(day, hour, minute, tz)
                        if cand is not None and cand <= end:
                            return cand
            day -= timedelta(days=1)
        return None

    def next(self, dt: datetime) -> datetime | None:
        """The first scheduled minute strictly after `dt`, or None if there is none within reach."""
        tz = dt.tzinfo
        start = dt.replace(second=0, microsecond=0)
        day = dt.date()
        for _ in range(_HORIZON_DAYS):
            if self._day_matches(day):
                for hour in sorted(self.hours):
                    for minute in sorted(self.minutes):
                        cand = self._at(day, hour, minute, tz)
                        if cand is not None and cand > start:
                            return cand
            day += timedelta(days=1)
        return None


def parse(expr: str) -> Cron:
    """Parse a 5-field cron expression; raises `CronError` with a clear message."""
    parts = expr.split()
    if len(parts) != 5:
        raise CronError(t("scheduler.err.fields", expr=expr, count=len(parts)))
    fields = [_field(expr, text, i) for i, text in enumerate(parts)]
    return Cron(expr, fields[0][0], fields[1][0], fields[2][0], fields[3][0], fields[4][0],
                fields[2][1], fields[4][1])
