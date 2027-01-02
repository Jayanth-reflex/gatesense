"""RailRadar client. https://railradar.in/docs"""

import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
BASE = "https://api.railradar.in/v1"
# The stops just north of Bolarum on each line. A train that comes from one of these is southbound.
NORTH = {"AKE", "BSX", "DAB", "DBV", "GDPL", "GWV", "KMC", "MED", "MMR", "MOB", "MUE", "MZL", "NED", "NZB", "PAU",
         "SHAN", "WDR"}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class RailRadar:
    def __init__(self, keys: list[str], client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(timeout=8)
        self.keys = keys
        self.expect = [0] * len(keys)  # requests each key should have left
        self.left: list[int | None] = [None] * len(keys)  # the same as RailRadar says with each answer. None: not heard yet

    async def _get(self, path: str, **params) -> dict:
        # The key with the most left goes first. Another one is tried only if that is refused or over its limit.
        for i in sorted(range(len(self.keys)), key=lambda i: -(self.expect[i] if self.left[i] is None else self.left[i])):
            r = await self.client.get(BASE + path, params=params, headers={"Authorization": f"Bearer {self.keys[i]}"})
            if "x-ratelimit-remaining-month" in r.headers:
                self.left[i] = int(r.headers["x-ratelimit-remaining-month"])
            elif r.status_code in (401, 403):
                self.left[i] = 0
            if r.status_code not in (401, 403, 429):
                break
        r.raise_for_status()
        return r.json()["data"]

    async def timetable(self, station: str) -> list[dict]:
        # Without includeIntermediate, trains that pass without stopping are left out.
        return parse_timetable(await self._get(f"/stations/{station}/trains", includeIntermediate="true"))

    async def board(self, station: str) -> list[dict]:
        return parse_board(await self._get(f"/stations/{station}/live", hours="8", includeIntermediate="true"))

    async def history(self, train: dict, station: str) -> dict:
        """The past average delay of a train_info row at the station."""
        try:
            data = await self._get(f"/trains/{train['number']}/delay")
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 404:
                raise
            data = {"route": []}
        return parse_history(data, station, train["day"], train["dep"])

    async def past_run(self, number: str, date: str, station: str) -> dict:
        """How late a past run was. date is the day it left its first station. Empty values if there is no record."""
        try:
            data = await self._get(f"/trains/{number}/live", date=date)
        except httpx.HTTPStatusError as e:
            if e.response.status_code not in (404, 422):
                raise
            data = {"route": []}
        return parse_past_run(data, station)


def parse_timetable(data: dict) -> list[dict]:
    rows = []
    for item in data["trains"]:
        train, stop = item["train"], item["stop"]
        arr, dep = stop.get("arrival") or stop.get("departure"), stop.get("departure") or stop.get("arrival")
        if not arr:
            continue
        # runDays is read as the day the train leaves its origin; shift it to this station.
        shift = (stop.get("departureDay") or stop.get("arrivalDay") or 1) - 1
        days = {(DAYS.index(d) + shift) % 7 for d in train["runDays"]}
        rows.append({
            "number": train["number"], "name": train["name"], "arr": arr, "dep": dep,
            "days": "".join(str(d) for d in sorted(days)),
            "type": train.get("type"), "source": (train.get("source") or {}).get("name"),
            "destination": (train.get("destination") or {}).get("name"),
            "halt": stop.get("stopType") != "pass-through", "day": shift + 1,
        })
    if not rows:
        raise ValueError("empty timetable")  # saving it would delete the one we have
    return rows


def parse_board(data: dict) -> list[dict]:
    rows = []
    for item in data["trains"]:
        try:
            row = _board_row(item)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            log.warning("train skipped: %r", e)  # one odd train must not lose the others
            continue
        if row:
            rows.append(row)
    if not rows:
        # Ten hours at Bolarum are never without trains. Taken as real, this would show "No train due".
        raise ValueError("empty board")
    return rows


def _board_row(item: dict) -> dict | None:
    train, live = item["train"], item["live"]
    arr = live.get("expectedArrivalTime") or live.get("expectedDepartureTime")
    # After a train leaves, the expected times stay as they were and departedAt is the real one.
    dep = live.get("departedAt") or live.get("expectedDepartureTime") or live.get("expectedArrivalTime")
    if not arr:
        return None
    kind, delay = live["type"], live.get("delayMinutes") or 0
    arr_ts, dep_ts = _ts(arr), _ts(dep)
    return {
        "number": train["number"], "name": train["name"],
        "sched": dep_ts - delay * 60, "arr": arr_ts, "dep": dep_ts, "delay_min": delay,
        # "not-started" and "scheduled" trains have no live position yet. A delay of 0 there means unknown.
        "live": kind not in ("not-started", "scheduled", "cancelled"), "cancelled": kind == "cancelled",
        "left": bool(live.get("departedAt")), "here": kind in ("at-station", "departed"),
    }


def parse_history(data: dict, station: str, day: int, dep: str) -> dict:
    """The history lists only stops. For a train that passes, use the stops just before and after."""
    route = data["route"]
    here = _minutes(day, dep)
    known = [s for s in route if None not in (s.get("arrivalDelayMinutes"), s.get("departureDelayMinutes"))]
    delays = [s["departureDelayMinutes"] for s in known if s["stationCode"] == station]
    if not delays:
        before = [s for s in known if s.get("scheduledDeparture")
                  and _minutes(s["day"], s["scheduledDeparture"]) <= here]
        after = [s for s in known if s.get("scheduledArrival") and _minutes(s["day"], s["scheduledArrival"]) >= here]
        delays = [s["departureDelayMinutes"] for s in before[-1:]] + [s["arrivalDelayMinutes"] for s in after[:1]]
    # Many local trains have no recorded departures, which count as 0 late, so use arrivals after the first station.
    points = [(_minutes(s["day"], s["scheduledDeparture"]), s["departureDelayMinutes"])
              for s in known if s is route[0] and s.get("scheduledDeparture")]
    points += [(_minutes(s["day"], s["scheduledArrival"]), s["arrivalDelayMinutes"])
               for s in known if s is not route[0] and s.get("scheduledArrival")]
    past = [[here - at, delay] for at, delay in points if at <= here]
    if past and station not in [s["stationCode"] for s in route]:  # passes: between the stops around it
        late = next(([at - here, delay] for at, delay in points if at > here), None)
        ahead, delay = past[-1]
        past.append([0, round(delay + (late[1] - delay) * ahead / (ahead + late[0])) if late else delay])
    before = [s["stationCode"] for s in route if s.get("scheduledDeparture")
              and _minutes(s["day"], s["scheduledDeparture"]) <= here and s["stationCode"] != station]
    after = [s["stationCode"] for s in route if s.get("scheduledArrival")
             and _minutes(s["day"], s["scheduledArrival"]) >= here and s["stationCode"] != station]
    south = None
    if NORTH.intersection(before[-1:]) or NORTH.intersection(after[:1]):
        south = bool(NORTH.intersection(before[-1:]))
    return {"delay": round(sum(delays) / len(delays)) if delays else None,
            "on_time": (data.get("summary") or {}).get("punctualityPercentage"),
            "past": past, "south": south}


def parse_past_run(data: dict, station: str) -> dict:
    """Trains that pass have no time at the station, so their delay comes from the stops just before and after."""
    route = data["route"]
    at = next((i for i, s in enumerate(route) if s["stationCode"] == station), None)
    here = route[at] if at is not None else {}
    delay = here.get("delayArrival", here.get("delayDeparture"))
    if delay is None and at is not None:
        before = [d for s in route[:at] if (d := s.get("delayDeparture", s.get("delayArrival"))) is not None]
        after = [d for s in route[at:] if (d := s.get("delayArrival", s.get("delayDeparture"))) is not None]
        around = before[-1:] + after[:1]
        delay = round(sum(around) / len(around)) if around else None
    arr, dep = here.get("actualArrival"), here.get("actualDeparture")
    return {"cancelled": data.get("status") == "cancelled", "delay_min": delay,
            "arr": _ts(arr) if arr else None, "dep": _ts(dep) if dep else None,
            "stops": [[s["stationCode"], s.get("delayArrival"), s.get("delayDeparture")]
                      for s in route if "delayArrival" in s or "delayDeparture" in s]}


def _minutes(day: int, hhmm: str) -> int:
    h, m = hhmm.split(":")[:2]
    return (day - 1) * 1440 + int(h) * 60 + int(m)


def _ts(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp())


def occurrences(row: dict, start: int, end: int) -> list[tuple[int, int]]:
    """(arrival, departure) of a timetable row for departures between start and end."""
    out = []
    day = datetime.fromtimestamp(start, IST).date() - timedelta(days=1)
    while day <= datetime.fromtimestamp(end, IST).date():
        if str(day.weekday()) in row["days"]:
            dep = _at(day, row["dep"])
            arr = _at(day, row["arr"])
            if arr > dep:  # stops across midnight
                arr -= 86400
            if start <= dep <= end:
                out.append((arr, dep))
        day += timedelta(days=1)
    return out


def _at(day, hhmm: str) -> int:
    h, m = hhmm.split(":")[:2]
    return int(datetime(day.year, day.month, day.day, int(h), int(m), tzinfo=IST).timestamp())
