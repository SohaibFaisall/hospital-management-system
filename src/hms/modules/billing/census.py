"""Bed-day counting by the hospital "midnight census" rule.

A patient is charged one bed day for each midnight (hospital local time) they spend
admitted, in the ward they occupied at that midnight. A stay that crosses no midnight
(a day case) is charged one day in the ward it started in.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Segment:
    """Time spent in one ward. Times are timezone-aware."""

    ward_type: str
    started_at: datetime
    ended_at: datetime


def count_bed_days(segments: list[Segment], timezone: ZoneInfo) -> dict[str, int]:
    if not segments:
        return {}
    ordered = sorted(segments, key=lambda s: s.started_at)
    stay_start, stay_end = ordered[0].started_at, ordered[-1].ended_at

    days: Counter[str] = Counter()
    midnight = _next_local_midnight(stay_start, timezone)
    while midnight <= stay_end:
        # Half-open on the left: a transfer at exactly midnight bills the ward left behind.
        ward = next(s.ward_type for s in ordered if s.started_at < midnight <= s.ended_at)
        days[ward] += 1
        midnight = _next_local_midnight(midnight, timezone)

    return dict(days) or {ordered[0].ward_type: 1}


def _next_local_midnight(after: datetime, timezone: ZoneInfo) -> datetime:
    local_date = after.astimezone(timezone).date() + timedelta(days=1)
    return datetime.combine(local_date, time(0), tzinfo=timezone)
