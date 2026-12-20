"""Time helpers. The database stores naive UTC; the API speaks timezone-aware UTC."""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator


def utcnow() -> datetime:
    return datetime.now(UTC)


def utcnow_naive() -> datetime:
    return to_utc_naive(utcnow())


def to_utc_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("Datetime must be timezone-aware")
    return value.astimezone(UTC).replace(tzinfo=None)


def as_utc(value: datetime) -> datetime:
    """Treat a naive value as UTC (as stored in the DB); convert aware values to UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]
"""Pydantic type for response fields: always serialised with a UTC offset."""
