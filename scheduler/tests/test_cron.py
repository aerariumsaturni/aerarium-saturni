"""The 5-field cron parser: the default schedules, OR semantics, DST, invalid expressions."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from scheduler.cron import CronError, parse

ZRH = ZoneInfo("Europe/Zurich")
UTC = timezone.utc


def local(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=ZRH)


def test_daily_default_matches_only_its_minute():
    cron = parse("0 7 * * *")
    assert cron.matches(local(2026, 12, 21, 7, 0))
    assert not cron.matches(local(2026, 12, 21, 7, 1))
    assert not cron.matches(local(2026, 12, 21, 8, 0))


def test_previous_is_the_latest_match_at_or_before():
    cron = parse("0 7 * * *")
    assert cron.previous(local(2026, 12, 21, 7, 0)) == local(2026, 12, 21, 7, 0)
    assert cron.previous(local(2026, 12, 21, 12, 30)) == local(2026, 12, 21, 7, 0)
    assert cron.previous(local(2026, 12, 21, 6, 59)) == local(2026, 12, 20, 7, 0)


def test_next_is_strictly_after():
    cron = parse("0 7 * * *")
    assert cron.next(local(2026, 12, 21, 7, 0)) == local(2026, 12, 22, 7, 0)
    assert cron.next(local(2026, 12, 21, 6, 0)) == local(2026, 12, 21, 7, 0)


def test_weekly_monday_and_monthly_defaults():
    weekly = parse("0 9 * * 1")  # 2026-12-21 is a Monday
    assert weekly.previous(local(2026, 12, 23, 10)) == local(2026, 12, 21, 9)
    assert weekly.next(local(2026, 12, 21, 9)) == local(2026, 12, 28, 9)
    monthly = parse("0 8 1 * *")
    assert monthly.previous(local(2026, 12, 21)) == local(2026, 12, 1, 8)
    assert monthly.next(local(2026, 12, 21)) == local(2027, 1, 1, 8)


def test_lists_ranges_and_steps():
    cron = parse("0,30 9-11 * * *")
    assert [cron.matches(local(2026, 12, 21, h, m)) for h, m in
            [(9, 0), (9, 30), (11, 30), (12, 0), (9, 15)]] == [True, True, True, False, False]
    step = parse("*/15 * * * *")
    assert step.next(local(2026, 12, 21, 10, 1)) == local(2026, 12, 21, 10, 15)
    ranged_step = parse("10-30/10 * * * *")
    assert [m for m in range(60) if ranged_step.matches(local(2026, 12, 21, 1, m))] == [10, 20, 30]
    assert parse("5/20 * * * *").matches(local(2026, 12, 21, 1, 45))


def test_sunday_is_zero_or_seven():
    assert parse("0 9 * * 0").matches(local(2026, 12, 20, 9))
    assert parse("0 9 * * 7").matches(local(2026, 12, 20, 9))


def test_day_of_month_and_weekday_are_ored_when_both_restricted():
    cron = parse("0 0 13 * 5")  # the 13th, or any Friday
    assert cron.matches(local(2026, 12, 13))      # a Sunday, the 13th
    assert cron.matches(local(2026, 12, 18))      # a Friday, not the 13th
    assert not cron.matches(local(2026, 12, 14))  # neither


def test_one_restricted_day_field_is_anded_with_the_star():
    assert not parse("0 0 13 * *").matches(local(2026, 12, 18))
    assert not parse("0 0 * * 5").matches(local(2026, 12, 13))


def test_no_match_within_reach_gives_none_or_raises():
    cron = parse("0 0 31 2 *")
    assert cron.previous(local(2026, 12, 21)) is None


def test_feb_29_is_found_across_years():
    assert parse("0 0 29 2 *").next(local(2026, 12, 21)) == local(2028, 2, 29)


def test_result_keeps_the_timezone_of_the_argument():
    assert parse("0 7 * * *").previous(datetime(2026, 12, 21, 12, tzinfo=UTC)).tzinfo is UTC


def test_second_pass_through_a_repeated_hour_does_not_match():
    # Zurich 2026-10-25: 03:00 CEST falls back to 02:00 CET, so 02:30 happens twice.
    cron = parse("30 2 * * *")
    first = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)    # 02:30 CEST
    second = datetime(2026, 10, 25, 1, 30, tzinfo=UTC)   # 02:30 CET
    assert cron.matches(first.astimezone(ZRH))
    assert not cron.matches(second.astimezone(ZRH))
    # an hour and a quarter after the first pass, the latest occurrence is still the first
    assert cron.previous(datetime(2026, 10, 25, 1, 45, tzinfo=UTC).astimezone(ZRH)) \
        == first.astimezone(ZRH)


def test_a_time_skipped_by_spring_forward_does_not_exist_that_day():
    # Zurich 2026-03-29: 02:00 CET jumps to 03:00 CEST, so 02:30 does not exist.
    cron = parse("30 2 * * *")
    assert cron.previous(local(2026, 3, 29, 10)) == local(2026, 3, 28, 2, 30)
    assert cron.next(local(2026, 3, 28, 12)) == local(2026, 3, 30, 2, 30)


def test_dst_change_keeps_wall_clock_time():
    cron = parse("0 7 * * *")
    before = cron.previous(local(2026, 3, 29, 8))
    assert before == local(2026, 3, 29, 7) and before.utcoffset().total_seconds() == 7200
    assert local(2026, 3, 28, 7).utcoffset().total_seconds() == 3600


@pytest.mark.parametrize("expr", [
    "", "* * * *", "* * * * * *", "60 * * * *", "* 24 * * *", "* * 0 * *", "* * 32 * *",
    "* * * 13 *", "* * * * 8", "a * * * *", "5-1 * * * *", "*/0 * * * *", "1-2-3 * * * *",
    "1,,2 * * * *", "*/x * * * *", "-1 * * * *",
])
def test_invalid_expressions_are_rejected_with_a_message(expr):
    with pytest.raises(CronError) as err:
        parse(expr)
    assert str(err.value)
    assert isinstance(err.value, ValueError)


def test_the_message_names_the_field():
    with pytest.raises(CronError, match="hour"):
        parse("0 25 * * *")
