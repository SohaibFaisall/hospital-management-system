"""The midnight-census rule, tested as a pure function."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from hms.modules.billing.census import Segment, count_bed_days

LONDON = ZoneInfo("Europe/London")


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def test_day_case_without_a_midnight_is_one_day():
    stay = [Segment("general", utc(2026, 1, 10, 9), utc(2026, 1, 10, 17))]

    assert count_bed_days(stay, LONDON) == {"general": 1}


def test_each_midnight_is_one_day():
    stay = [Segment("general", utc(2026, 1, 10, 14), utc(2026, 1, 13, 10))]

    assert count_bed_days(stay, LONDON) == {"general": 3}


def test_each_night_is_billed_to_the_ward_occupied_at_midnight():
    stay = [
        Segment("general", utc(2026, 1, 10, 10), utc(2026, 1, 11, 15)),
        Segment("icu", utc(2026, 1, 11, 15), utc(2026, 1, 14, 9)),
    ]

    assert count_bed_days(stay, LONDON) == {"general": 1, "icu": 3}


def test_transfer_exactly_at_midnight_bills_the_ward_left_behind():
    stay = [
        Segment("general", utc(2026, 1, 10, 10), utc(2026, 1, 11, 0)),
        Segment("icu", utc(2026, 1, 11, 0), utc(2026, 1, 11, 8)),
    ]

    assert count_bed_days(stay, LONDON) == {"general": 1}


def test_midnight_is_the_hospitals_local_midnight_not_utc():
    # British Summer Time: local midnight is 23:00 UTC.
    # 23:30 on 1 July -> 00:30 on 3 July, local time: two local midnights, one UTC midnight.
    stay = [Segment("maternity", utc(2026, 7, 1, 22, 30), utc(2026, 7, 2, 23, 30))]

    assert count_bed_days(stay, LONDON) == {"maternity": 2}
    assert count_bed_days(stay, ZoneInfo("UTC")) == {"maternity": 1}


def test_segments_may_arrive_in_any_order():
    stay = [
        Segment("icu", utc(2026, 1, 11, 15), utc(2026, 1, 12, 9)),
        Segment("general", utc(2026, 1, 10, 10), utc(2026, 1, 11, 15)),
    ]

    assert count_bed_days(stay, LONDON) == {"general": 1, "icu": 1}
