"""RailRadar client. https://railradar.in/docs"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

IST = ZoneInfo("Asia/Kolkata")
BASE = "https://api.railradar.in/v1"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class RailRadar:
    def __init__(self, key: str, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(timeout=15)
        self.headers = {"Authorization": f"Bearer {key}"}

    async def _get(self, path: str, **params) -> dict:
        r = await self.client.get(BASE + path, params=params, headers=self.headers)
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
    return rows


def parse_board(data: dict) -> list[dict]:
    if not data["trains"]:
        # Ten hours at Bolarum are never without trains. Taken as real, this would show "No train due".
        raise ValueError("empty board")
    rows = []
    for item in data["trains"]:
        train, live = item["train"], item["live"]
        arr = live.get("expectedArrivalTime") or live.get("expectedDepartureTime")
        # After a train leaves, the expected times stay as they were and departedAt is the real one.
        dep = live.get("departedAt") or live.get("expectedDepartureTime") or live.get("expectedArrivalTime")
        if not arr:
            continue
        kind, delay = live["type"], live.get("delayMinutes") or 0
        arr_ts, dep_ts = _ts(arr), _ts(dep)
        rows.append({
            "number": train["number"], "name": train["name"],
            "sched": dep_ts - delay * 60, "arr": arr_ts, "dep": dep_ts, "delay_min": delay,
            # "not-started" and "scheduled" trains have no live position yet. A delay of 0 there means unknown.
            "live": kind not in ("not-started", "scheduled", "cancelled"), "cancelled": kind == "cancelled",
            "left": bool(live.get("departedAt")),
        })
    return rows


def parse_history(data: dict, station: str, day: int, dep: str) -> dict:
    """The history lists only stops. For a train that passes, use the stops just before and after."""
    route = data["route"]
    here = _minutes(day, dep)
    delays = [s["departureDelayMinutes"] for s in route if s["stationCode"] == station]
    if not delays:
        before = [s for s in route if s.get("scheduledDeparture")
                  and _minutes(s["day"], s["scheduledDeparture"]) <= here]
        after = [s for s in route if s.get("scheduledArrival") and _minutes(s["day"], s["scheduledArrival"]) >= here]
        delays = [s["departureDelayMinutes"] for s in before[-1:]] + [s["arrivalDelayMinutes"] for s in after[:1]]
    return {"delay": round(sum(delays) / len(delays)) if delays else None,
            "on_time": (data.get("summary") or {}).get("punctualityPercentage")}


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
