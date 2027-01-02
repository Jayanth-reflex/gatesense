"""Past runs and what they show: which to look up each day, the weather, and the patterns in them."""

import random
from collections import Counter, defaultdict
from datetime import datetime
from math import sqrt
from statistics import mean, median, stdev

import httpx

from .feed import IST

# Telangana general holidays, G.O.Rt.No.1743 for 2027. Add the next year's list each December.
HOLIDAYS = {
    "2024-09-07": "Vinayaka Chavithi", "2024-09-17": "Milad-un-Nabi",  # the days of the 2024 data
    "2026-12-25": "Christmas", "2026-12-26": "Day after Christmas",
    "2027-01-14": "Bhogi", "2027-01-15": "Sankranti", "2027-01-26": "Republic Day", "2027-03-06": "Maha Shivaratri",
    "2027-03-10": "Ramzan", "2027-03-11": "Day after Ramzan", "2027-03-23": "Holi", "2027-03-26": "Good Friday",
    "2027-04-05": "Babu Jagjivan Ram Jayanti", "2027-04-07": "Ugadi", "2027-04-14": "Ambedkar Jayanti",
    "2027-04-15": "Sri Rama Navami", "2027-05-17": "Bakrid", "2027-06-16": "Muharram", "2027-08-02": "Bonalu",
    "2027-08-15": "Independence Day", "2027-08-26": "Sri Krishna Ashtami", "2027-09-04": "Vinayaka Chavithi",
    "2027-10-02": "Gandhi Jayanti", "2027-10-07": "Saddula Bathukamma", "2027-10-09": "Dasara",
    "2027-10-10": "Day after Dasara", "2027-10-29": "Deepavali", "2027-11-14": "Guru Nanak Jayanti",
    "2027-12-25": "Christmas", "2027-12-26": "Day after Christmas",
}
WEATHER = "https://archive-api.open-meteo.com/v1/archive"
RAIN_MM = 2.5  # the weather office calls a day with this much rain a rainy day
MUCH_LATER_MIN = 15
OLD_DATA = 2025  # runs before this year are from another timetable, so they are compared only with each other
OWN_RUNS = 5  # with fewer runs of its own, a train is compared with RailRadar's average
DAY_RUNS = 5  # a day with fewer runs says little
EMPTY_RUNS = 2  # RailRadar has no times for some special trains. After this many empty answers, stop asking
CLEAR_DAYS, CLEAR_Z = 8, 4  # with 4 and 3, one in five tests on random data called a weekday worse


def choose(runs: list[dict], saved: list[dict], n: int) -> list[dict]:
    """The n runs to look up, spread evenly over days first and trains second."""
    day = lambda r: datetime.fromtimestamp(r["sched"], IST).date()
    have = {(r["number"], r["started"]) for r in saved}
    empty = Counter(r["number"] for r in saved if r["delay_min"] is None and not r["cancelled"])
    known = {r["number"] for r in saved if r["delay_min"] is not None}
    skip = {number for number, n in empty.items() if n >= EMPTY_RUNS} - known
    left = [r for r in runs if (r["number"], r["started"]) not in have and r["number"] not in skip]
    random.shuffle(left)  # so a train is not always looked up on the same weekday
    days, trains = Counter(map(day, saved)), Counter(r["number"] for r in saved)
    out = []
    while left and len(out) < n:
        r = min(left, key=lambda r: (days[day(r)], trains[r["number"]]))
        left.remove(r)
        out.append(r)
        days[day(r)] += 1
        trains[r["number"]] += 1
    return out


async def weather(client: httpx.AsyncClient, start: str, end: str) -> list[dict]:
    """Rain at Bolarum on each day. Free from open-meteo.com, no key. The last few days can still be missing."""
    r = await client.get(WEATHER, params={
        "latitude": 17.53, "longitude": 78.52, "daily": "weather_code,precipitation_sum",
        "start_date": start, "end_date": end, "timezone": "Asia/Kolkata"})
    r.raise_for_status()
    daily = r.json()["daily"]
    rows = zip(daily["time"], daily["weather_code"], daily["precipitation_sum"])
    return [{"day": day, "weather_code": code, "rain_mm": rain} for day, code, rain in rows if rain is not None]


def patterns(runs: list[dict], rain: dict[str, float], usual: dict[str, int]) -> dict:
    """How often trains were much later than their own normal, by weekday, holiday, rain and day.

    Different trains are recorded each day, so each is compared with itself. A difference is called
    clear only if it holds from day to day, because one bad day makes many trains late together.
    """
    own = defaultdict(list)
    for r in runs:
        r["day"] = datetime.fromtimestamp(r["sched"], IST).date()
        own[r["number"], r["day"].year < OLD_DATA].append(r["delay_min"])
    days = defaultdict(list)
    for r in runs:
        old = r["day"].year < OLD_DATA
        delays = own[r["number"], old]
        normal = median(delays) if len(delays) >= OWN_RUNS else None if old else usual.get(r["number"])
        if normal is not None:
            days[r["day"]].append(r["delay_min"] - normal > MUCH_LATER_MIN)

    def group(picked) -> dict:
        inside = {d: late for d, late in days.items() if picked(d)}
        a = [mean(late) for late in inside.values() if len(late) >= DAY_RUNS]
        b = [mean(late) for d, late in days.items() if d not in inside and len(late) >= DAY_RUNS]
        gap = 0
        if min(len(a), len(b)) >= CLEAR_DAYS:
            spread = sqrt(stdev(a) ** 2 / len(a) + stdev(b) ** 2 / len(b))
            gap = mean(a) - mean(b) if abs(mean(a) - mean(b)) > CLEAR_Z * spread else 0
        return {"n": sum(map(len, inside.values())), "days": len(a), "late": sum(map(sum, inside.values())),
                "clear": (gap > 0) - (gap < 0)}

    known = {d: rain[str(d)] >= RAIN_MM for d in days if str(d) in rain}
    return {
        "weekday": [group(lambda d: d.weekday() == i) for i in range(7)],
        "holiday": group(lambda d: str(d) in HOLIDAYS), "ordinary": group(lambda d: str(d) not in HOLIDAYS),
        "rain": group(lambda d: known.get(d) is True), "dry": group(lambda d: known.get(d) is False),
        "days": [{"day": str(d), "n": len(late), "late": sum(late), "holiday": HOLIDAYS.get(str(d)),
                  "rain": known.get(d, False)}
                 for d, late in sorted(days.items(), reverse=True) if len(late) >= DAY_RUNS and d.year >= OLD_DATA][:30],
    }
