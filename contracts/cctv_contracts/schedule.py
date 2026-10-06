"""Weekly schedules: store opening hours, rule schedules, shifts and breaks (CV-FR-12, CV-FR-81).

Days are numbered like :meth:`datetime.weekday`: ``0`` = Monday ... ``6`` = Sunday.

Window semantics
----------------
* ``start < end``  – active on each listed day from ``start`` (inclusive) to ``end`` (exclusive).
* ``start > end``  – crosses midnight: active from ``start`` on a listed day until ``end`` on the
  following day. "Mon 22:00-02:00" covers Monday 22:00 to Tuesday 02:00.
* ``start == end`` – the whole listed day (24 hours).

All evaluation happens in the store's local timezone (IANA name, default ``Asia/Jakarta``).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator

DEFAULT_TIMEZONE = "Asia/Jakarta"
ALL_DAYS: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)


@lru_cache(maxsize=128)
def get_zone(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:  # ValueError for malformed keys
        raise ValueError(f"unknown timezone {tz_name!r}") from exc


def validate_timezone(tz_name: str) -> str:
    get_zone(tz_name)
    return tz_name


def ensure_utc(dt: datetime) -> datetime:
    """Treat naive datetimes as UTC and convert aware ones to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_local(dt: datetime, tz_name: str) -> datetime:
    return ensure_utc(dt).astimezone(get_zone(tz_name))


def _validate_days(days: list[int]) -> list[int]:
    if not days:
        raise ValueError("at least one day must be selected")
    for d in days:
        if not 0 <= d <= 6:
            raise ValueError("days must be between 0 (Monday) and 6 (Sunday)")
    return sorted(set(days))


def _time_in_range(t: time, start: time, end: time) -> bool:
    """Time-of-day containment with midnight crossing; ``start == end`` means always."""
    if start == end:
        return True
    if start < end:
        return start <= t < end
    return t >= start or t < end


class TimeWindow(BaseModel):
    """A weekly recurring window, e.g. Mon-Fri 07:00-15:00."""

    model_config = ConfigDict(frozen=True)

    days: list[int] = Field(default_factory=lambda: list(ALL_DAYS))
    start: time
    end: time

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        return _validate_days(v)

    @field_validator("start", "end")
    @classmethod
    def _strip_tz(cls, v: time) -> time:
        return v.replace(tzinfo=None, microsecond=0)

    @property
    def crosses_midnight(self) -> bool:
        return self.start > self.end

    def contains(self, local_dt: datetime) -> bool:
        """``local_dt`` must already be in the store's timezone."""
        t = local_dt.time().replace(tzinfo=None)
        day = local_dt.weekday()
        if self.start == self.end:
            return day in self.days
        if self.start < self.end:
            return day in self.days and self.start <= t < self.end
        # Crosses midnight: the evening part belongs to the listed day, the morning part to
        # the day after a listed day.
        if t >= self.start:
            return day in self.days
        if t < self.end:
            return (day - 1) % 7 in self.days
        return False

    def occurrence_start(self, local_dt: datetime) -> datetime | None:
        """Start of the occurrence containing ``local_dt`` (``None`` if not inside)."""
        if not self.contains(local_dt):
            return None
        d = local_dt.date()
        if self.start == self.end:
            return datetime.combine(d, time(0, 0), tzinfo=local_dt.tzinfo)
        if self.crosses_midnight and local_dt.time().replace(tzinfo=None) < self.end:
            d = d - timedelta(days=1)
        return datetime.combine(d, self.start, tzinfo=local_dt.tzinfo)

    def duration(self) -> timedelta:
        if self.start == self.end:
            return timedelta(hours=24)
        s = datetime.combine(date(2000, 1, 3), self.start)
        e = datetime.combine(date(2000, 1, 3), self.end)
        if e <= s:
            e += timedelta(days=1)
        return e - s


def windows_active(windows: Iterable[TimeWindow], local_dt: datetime) -> bool:
    return any(w.contains(local_dt) for w in windows)


class BreakWindow(BaseModel):
    """A break inside a shift (time of day only); may cross midnight for overnight shifts."""

    model_config = ConfigDict(frozen=True)

    start: time
    end: time

    @field_validator("start", "end")
    @classmethod
    def _strip_tz(cls, v: time) -> time:
        return v.replace(tzinfo=None, microsecond=0)

    def contains_time(self, t: time) -> bool:
        if self.start == self.end:
            return False  # a zero-length break never applies
        return _time_in_range(t.replace(tzinfo=None), self.start, self.end)


class ShiftSchedule(BaseModel):
    """Shift timing shared by ``ShiftConfig`` (edge) and the backend shift model."""

    days: list[int] = Field(default_factory=lambda: list(ALL_DAYS))
    start: time
    end: time
    breaks: list[BreakWindow] = Field(default_factory=list)

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        return _validate_days(v)

    @property
    def window(self) -> TimeWindow:
        return TimeWindow(days=self.days, start=self.start, end=self.end)

    def is_on_shift(self, local_dt: datetime) -> bool:
        """Shift window is active (breaks included)."""
        return self.window.contains(local_dt)

    def in_break(self, local_dt: datetime) -> bool:
        if not self.is_on_shift(local_dt):
            return False
        t = local_dt.time().replace(tzinfo=None)
        return any(b.contains_time(t) for b in self.breaks)

    def is_working_time(self, local_dt: datetime) -> bool:
        """On shift and not on a break – employee rules are only evaluated then."""
        return self.is_on_shift(local_dt) and not self.in_break(local_dt)

    def occurrence_start(self, local_dt: datetime) -> datetime | None:
        return self.window.occurrence_start(local_dt)
