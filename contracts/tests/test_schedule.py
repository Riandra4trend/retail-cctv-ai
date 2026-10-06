from datetime import datetime, time, timedelta, timezone

import pytest
from pydantic import ValidationError

from cctv_contracts.schedule import (
    BreakWindow,
    ShiftSchedule,
    TimeWindow,
    ensure_utc,
    to_local,
    validate_timezone,
    windows_active,
)

JKT = timezone(timedelta(hours=7))


def dt(day: int, hh: int, mm: int = 0) -> datetime:
    # 2026-10-05 is a Monday.
    return datetime(2026, 10, 5 + day, hh, mm, tzinfo=JKT)


def test_simple_window():
    w = TimeWindow(days=[0, 1, 2, 3, 4], start=time(7), end=time(15))
    assert w.contains(dt(0, 7))
    assert w.contains(dt(0, 14, 59))
    assert not w.contains(dt(0, 15))  # end exclusive
    assert not w.contains(dt(5, 10))  # Saturday


def test_window_crossing_midnight_belongs_to_start_day():
    w = TimeWindow(days=[0], start=time(22), end=time(2))  # Monday night
    assert w.contains(dt(0, 23))
    assert w.contains(dt(1, 1, 30))  # Tuesday early morning
    assert not w.contains(dt(1, 23))  # Tuesday night is not listed
    assert not w.contains(dt(0, 1))  # Monday early morning belongs to Sunday's window
    assert w.occurrence_start(dt(1, 1)) == dt(0, 22)
    assert w.duration() == timedelta(hours=4)


def test_window_sunday_to_monday_wraps():
    w = TimeWindow(days=[6], start=time(20), end=time(4))
    assert w.contains(dt(0, 3))  # Monday 03:00 after Sunday night


def test_full_day_window():
    w = TimeWindow(days=[2], start=time(0), end=time(0))
    assert w.contains(dt(2, 0)) and w.contains(dt(2, 23, 59))
    assert not w.contains(dt(3, 0))
    assert w.duration() == timedelta(hours=24)


def test_window_validation():
    with pytest.raises(ValidationError):
        TimeWindow(days=[], start=time(1), end=time(2))
    with pytest.raises(ValidationError):
        TimeWindow(days=[7], start=time(1), end=time(2))
    w = TimeWindow(days=[3, 1, 1], start="07:00", end="15:30")
    assert w.days == [1, 3]


def test_windows_active_any():
    ws = [
        TimeWindow(days=[0], start=time(7), end=time(10)),
        TimeWindow(days=[0], start=time(17), end=time(21)),
    ]
    assert windows_active(ws, dt(0, 18))
    assert not windows_active(ws, dt(0, 12))
    assert not windows_active([], dt(0, 12))


def test_shift_breaks_and_working_time():
    s = ShiftSchedule(
        days=[0, 1, 2, 3, 4],
        start=time(7),
        end=time(15),
        breaks=[BreakWindow(start=time(11), end=time(11, 30))],
    )
    assert s.is_working_time(dt(0, 10))
    assert s.in_break(dt(0, 11, 15))
    assert not s.is_working_time(dt(0, 11, 15))
    assert not s.in_break(dt(0, 16))  # off shift is never "in break"


def test_overnight_shift_break_after_midnight():
    s = ShiftSchedule(days=[4], start=time(22), end=time(6), breaks=[{"start": "02:00", "end": "02:30"}])
    assert s.is_working_time(dt(4, 23))
    assert s.in_break(dt(5, 2, 10))  # Saturday 02:10, still Friday's shift
    assert s.occurrence_start(dt(5, 3)) == dt(4, 22)


def test_zero_length_break_never_applies():
    assert not BreakWindow(start=time(1), end=time(1)).contains_time(time(1))


def test_timezone_helpers():
    assert validate_timezone("Asia/Jakarta") == "Asia/Jakarta"
    with pytest.raises(ValueError):
        validate_timezone("Mars/Olympus")
    naive = datetime(2026, 10, 5, 0, 0)
    assert ensure_utc(naive).tzinfo == timezone.utc
    local = to_local(datetime(2026, 10, 5, 0, 0, tzinfo=timezone.utc), "Asia/Jakarta")
    assert local.hour == 7
