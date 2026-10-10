"""Shared timetable helpers: which calendar days a schedule row runs on, and the
local crossing times near a given day.

``days_of_week`` and the arr/dep times are station-local — they describe when the
train is AT this station — so ``day_offset`` (journey day N from the origin) is
deliberately not applied when placing a crossing on the calendar.

Every consumer (prediction engine, poller, pattern mining, simulator) goes
through these two functions so they can never disagree about whether a train
runs on a given day.
"""

import re
from datetime import date, datetime, time, timedelta, tzinfo

DAY_ABBR = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")  # date.weekday(): 0=Mon


def runs_on(days_of_week: str | None, d: date) -> bool:
    """True if a schedule row with ``days_of_week`` runs on calendar date ``d``.

    Accepts 'DAILY'/'ALL'/'*', a 7-char binary mask (Mon..Sun, e.g. '1111100'),
    or a list of day names/abbreviations ('MON,WED,FRI', 'Monday Friday').
    Unknown formats run every day: a spurious predicted closure is a smaller
    failure than silently dropping a real train.
    """
    if not days_of_week:
        return True
    spec = days_of_week.strip().upper()
    if spec in ("", "DAILY", "ALL", "*"):
        return True
    wd = d.weekday()
    if len(spec) == 7 and set(spec) <= {"0", "1"}:
        return spec[wd] == "1"
    tokens = {t[:3] for t in re.split(r"[^A-Z]+", spec) if t}
    if tokens & set(DAY_ABBR):
        return DAY_ABBR[wd] in tokens
    return True


def local_crossings(
    sched_time: time, days_of_week: str | None, around: date, tz: tzinfo
) -> list[datetime]:
    """Scheduled crossing datetimes (tz-aware) on ``around`` and its two
    neighbouring days, so callers working near midnight see both sides."""
    out: list[datetime] = []
    for k in (-1, 0, 1):
        day = around + timedelta(days=k)
        if runs_on(days_of_week, day):
            out.append(datetime.combine(day, sched_time, tzinfo=tz))
    return out
