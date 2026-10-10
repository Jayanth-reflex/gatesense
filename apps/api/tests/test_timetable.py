"""Pure-logic tests for the shared running-day / crossing helpers — no database."""

from datetime import date, time
from zoneinfo import ZoneInfo

from gatesense.timetable import local_crossings, runs_on

IST = ZoneInfo("Asia/Kolkata")
WED = date(2026, 7, 15)
SAT = date(2026, 7, 18)


def test_daily_and_blank_run_every_day():
    for spec in (None, "", "DAILY", "daily", "ALL", "*"):
        assert runs_on(spec, WED)
        assert runs_on(spec, SAT)


def test_day_list_with_abbreviations_and_full_names():
    assert runs_on("MON,TUE,WED,THU,FRI", WED)
    assert not runs_on("MON,TUE,WED,THU,FRI", SAT)
    assert runs_on("Monday Wednesday", WED)
    assert runs_on(" sat , sun ", SAT)


def test_binary_mask_is_monday_first():
    assert runs_on("1111100", WED)
    assert not runs_on("1111100", SAT)
    assert runs_on("0000011", SAT)


def test_unknown_format_fails_open():
    # Dropping a real train silently is worse than one spurious prediction.
    assert runs_on("WEEKLY-X", WED)


def test_local_crossings_cover_both_sides_of_midnight():
    crossings = local_crossings(time(0, 2), "DAILY", WED, IST)
    assert [c.date() for c in crossings] == [date(2026, 7, 14), WED, date(2026, 7, 16)]
    assert all(c.tzinfo is not None for c in crossings)


def test_local_crossings_skip_non_running_days():
    # Weekdays only, around a Saturday: only the Friday crossing exists.
    crossings = local_crossings(time(9, 0), "MON,TUE,WED,THU,FRI", SAT, IST)
    assert [c.date() for c in crossings] == [date(2026, 7, 17)]
