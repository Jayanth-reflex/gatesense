"""Closure forecast and status rules. No I/O. All times are unix seconds."""

from dataclasses import dataclass, field

LEAD_S = 180  # guess: gate shuts this long before the train arrives
CLEAR_S = 60  # guess: gate opens this long after the train is off it
MERGE_GAP_S = 120
MIN_LIVE_S = 120  # a train still on its way at the last check is at least this far off
# Real stops, from 118 past runs. The timetable says 1 minute for almost all of them.
DWELL_S = {"Suburban": 120}
DWELL_OTHER_S = 300
# How many minutes later than forecast trains really arrived, as ten equally likely cases, by minutes ahead.
# From 205 past runs of trains that stop at Bolarum, 10 to 30 December 2026.
ERRORS_LIVE = (
    (5, (-2, -1, 0, 0, 2, 4, 8, 13, 22, 46)),
    (15, (-7, -3, -2, -1, 0, 2, 4, 6, 14, 28)),
    (30, (-8, -3, -1, 0, 1, 3, 6, 9, 16, 29)),
    (60, (-13, -8, -4, -1, 1, 4, 8, 11, 16, 26)),
    (120, (-22, -15, -11, -7, -3, 1, 5, 9, 15, 30)),
    (99999, (-35, -19, -11, -4, 1, 6, 14, 24, 35, 56)),
)
ERRORS_TIMETABLE = (
    (30, (-8, -4, -2, 1, 2, 4, 14, 27, 41, 59)),
    (60, (-14, -7, -4, -2, 1, 4, 10, 15, 27, 66)),
    (99999, (-22, -13, -7, -4, -2, 1, 4, 11, 22, 55)),
)
REPORT_TTL_S = 600
MATCH_S = 600  # a report this close to a forecast edge is about that closure

SHUT_KINDS = ("shut", "just_shut")
OPEN_KINDS = ("open", "just_opened")


@dataclass
class Train:
    number: str
    name: str
    sched: int
    arr: int
    dep: int
    live: bool
    delay_min: int | None = None  # None: nothing known beyond the timetable
    usual_delay_min: int | None = None
    south: bool = True  # the gate is just south of the platforms: southbound trains cross it as they leave
    here: bool = False  # at the station or gone, so its time is no longer a forecast

    @property
    def off_gate(self) -> int:
        return self.dep if self.south else self.arr


@dataclass
class Habit:
    """What past runs say about a train."""
    past: list = field(default_factory=list)  # [minutes before Bolarum, average delay there], from its first station
    usual: int = 0  # average delay on arrival at Bolarum
    dwell_s: int | None = None  # None: as in the timetable
    south: bool = True

    def delay_at(self, minutes: float) -> float:
        """Average delay at the point this many timetable minutes before Bolarum."""
        after = (0, self.usual)
        for m, d in reversed(self.past):
            if m >= minutes:
                return after[1] + (d - after[1]) * (minutes - after[0]) / ((m - after[0]) or 1)
            after = (m, d)
        return after[1]


@dataclass
class Closure:
    shut: int
    open: int
    live: bool
    trains: list[Train] = field(default_factory=list)


@dataclass
class Report:
    at: int
    kind: str
    device: str
    ip: str


def expect(run: dict, habit: Habit) -> tuple[int, int]:
    """(arrival, departure) of a train on the board, better than the board's own guess.

    The board adds the delay at the last station to the timetable. But trains lose or make up time on the way,
    and one that has not left its first station cannot be here sooner than the journey takes.
    """
    arr, dep, at, delay = run["arr"], run["dep"], run["updated"], run["delay_min"] or 0
    if run.get("here"):
        return arr, dep
    if run["live"]:
        ahead = max(0, arr - at) / 60
        # Close in, the train's own delay says more than the average does.
        change = (habit.usual - habit.delay_at(ahead)) * min(ahead / 60, 1)
        new = max(round(arr + change * 60), at + MIN_LIVE_S)
    else:
        journey = habit.past[0][0] * 60 if habit.past else 0
        new = max(arr + max(0, habit.usual - delay) * 60, at + journey)
    return new, new + stop_s(arr, dep, habit)


def stop_s(arr: int, dep: int, habit: Habit) -> int:
    return dep - arr if habit.dwell_s is None else habit.dwell_s


def chance_shut(at: int, now: int, trains: list[Train], lead_s: int = LEAD_S, clear_s: int = CLEAR_S) -> float:
    """How likely a train keeps the gate shut at this time, from how wrong past forecasts were."""
    clear = 1.0
    for t in trains:
        table = ERRORS_LIVE if t.live else ERRORS_TIMETABLE
        errors = [0] if t.here else next(e for limit, e in table if t.arr - now < limit * 60)
        hits = sum(t.arr - lead_s <= at - e * 60 < t.off_gate + clear_s for e in errors)
        clear *= 1 - hits / len(errors)
    return 1 - clear


def forecast(trains: list[Train], lead_s: int = LEAD_S, clear_s: int = CLEAR_S) -> list[Closure]:
    """One closure per train, joined where the gate would barely reopen."""
    out: list[Closure] = []
    for t in sorted(trains, key=lambda t: t.arr):
        shut, open_ = t.arr - lead_s, t.off_gate + clear_s
        if out and shut - out[-1].open < MERGE_GAP_S:
            last = out[-1]
            last.open = max(last.open, open_)
            last.live = last.live and t.live
            last.trains.append(t)
        else:
            out.append(Closure(shut, open_, t.live, [t]))
    return out


def usual_day(closures: list[Closure], start: int) -> dict:
    """Totals for the day from start: minutes shut in each 10 minutes, and the longest clear times by day."""
    end = start + 86400
    minutes = [round(sum(max(0, min(c.open, a + 600) - max(c.shut, a)) for c in closures) / 60, 1)
               for a in range(start, end, 600)]
    gaps = []
    free = start + 6 * 3600
    for c in closures:
        until = min(c.shut, start + 22 * 3600)
        if until > free:
            gaps.append({"from": free, "to": until})
        free = max(free, c.open)
    if free < start + 22 * 3600:
        gaps.append({"from": free, "to": start + 22 * 3600})
    gaps = sorted(gaps, key=lambda g: g["from"] - g["to"])[:3]
    return {"closures": sum(start <= c.shut < end for c in closures), "minutes": minutes,
            "gaps": sorted(gaps, key=lambda g: g["from"])}


def status(now: int, reports: list[Report], closures: list[Closure], feed_ok: bool, lead_s: int = LEAD_S) -> dict:
    """First match wins. Train times never produce 'open'."""
    recent = sorted((r for r in reports if 0 <= now - r.at <= REPORT_TTL_S), key=lambda r: r.at)
    current = next((c for c in closures if c.shut <= now < c.open), None)

    if recent and recent[-1].kind in SHUT_KINDS:
        return _reported("shut", _run_at_end(recent, SHUT_KINDS))
    opens = _run_at_end(recent, OPEN_KINDS)
    # Two different people, and no train has shut the gate since the last of them.
    begun = [s for s in (t.arr - lead_s for t in current.trains) if s <= now] if current else []
    if _people(opens) >= 2 and not (begun and max(begun) > opens[-1].at):
        return _reported("open", opens)
    if current:
        return {"state": "likely_shut"}
    if feed_ok:
        return {"state": "no_train_due"}
    return {"state": "not_sure"}


def _run_at_end(reports: list[Report], kinds: tuple) -> list[Report]:
    """The unbroken run of these kinds at the end of the list."""
    run: list[Report] = []
    for r in reversed(reports):
        if r.kind not in kinds:
            break
        run.insert(0, r)
    return run


def _people(reports: list[Report]) -> int:
    # Clearing cookies makes a new device but not a new address, so count the smaller.
    return min(len({r.device for r in reports}), len({r.ip for r in reports}))


def _reported(state: str, reports: list[Report]) -> dict:
    return {"state": state, "people": _people(reports), "reported_at": reports[-1].at}


def judge(at: int, kind: str, closures: list[Closure]) -> dict:
    """Compare a report with the forecast that stood when it was made.

    error_s: actual minus forecast. number and sched: the train it is about, to look up its real time later.
    """
    result: dict = {"error_s": None, "number": None, "sched": None, "live": None, "unscheduled": False}
    if kind in ("just_shut", "just_opened"):
        shut = kind == "just_shut"
        edge = (lambda c: c.shut) if shut else (lambda c: c.open)
        c = min(closures, key=lambda c: abs(edge(c) - at), default=None)
        if c and abs(edge(c) - at) <= MATCH_S:
            t = min(c.trains, key=lambda t: t.arr) if shut else max(c.trains, key=lambda t: t.off_gate)
            return result | {"error_s": at - edge(c), "number": t.number, "sched": t.sched, "live": c.live}
    if kind in SHUT_KINDS:
        near = any(c.shut - MATCH_S <= at <= c.open + MATCH_S for c in closures)
        result["unscheduled"] = not near
    return result
