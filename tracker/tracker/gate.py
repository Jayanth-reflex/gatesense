"""Closure forecast and status rules. No I/O. All times are unix seconds."""

from dataclasses import dataclass, field

LEAD_S = 180  # guess: gate shuts this long before the train arrives
CLEAR_S = 120  # guess: gate opens this long after the train leaves
MERGE_GAP_S = 120
# Real departures on 2026-12-26 were often 9 to 11 minutes off even within the hour, so these are not generous.
SPREAD_LIVE_S = 300
SPREAD_TIMETABLE_S = 600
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


@dataclass
class Closure:
    shut: int
    open: int
    live: bool
    trains: list[Train] = field(default_factory=list)

    @property
    def spread(self) -> int:
        return SPREAD_LIVE_S if self.live else SPREAD_TIMETABLE_S


@dataclass
class Report:
    at: int
    kind: str
    device: str
    ip: str


def forecast(trains: list[Train], lead_s: int = LEAD_S, clear_s: int = CLEAR_S) -> list[Closure]:
    """One closure per train, joined where the gate would barely reopen."""
    out: list[Closure] = []
    for t in sorted(trains, key=lambda t: t.arr):
        shut, open_ = t.arr - lead_s, t.dep + clear_s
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


def status(now: int, reports: list[Report], closures: list[Closure], feed_ok: bool) -> dict:
    """First match wins. Train times never produce 'open'."""
    recent = sorted((r for r in reports if 0 <= now - r.at <= REPORT_TTL_S), key=lambda r: r.at)
    current = next((c for c in closures if c.shut <= now < c.open), None)

    if recent and recent[-1].kind in SHUT_KINDS:
        return _reported("shut", _run_at_end(recent, SHUT_KINDS))
    opens = _run_at_end(recent, OPEN_KINDS)
    # Two different people, and no closure has begun since the last of them.
    if _people(opens) >= 2 and not (current and current.shut > opens[-1].at):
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

    error_s: actual minus forecast. sample_s: the lead or clearing time it shows.
    """
    result: dict = {"error_s": None, "sample_s": None, "live": None, "unscheduled": False}
    if kind == "just_shut":
        c = min(closures, key=lambda c: abs(c.shut - at), default=None)
        if c and abs(c.shut - at) <= MATCH_S:
            return result | {"error_s": at - c.shut, "sample_s": c.trains[0].arr - at, "live": c.live}
    elif kind == "just_opened":
        c = min(closures, key=lambda c: abs(c.open - at), default=None)
        if c and abs(c.open - at) <= MATCH_S:
            last_dep = max(t.dep for t in c.trains)
            return result | {"error_s": at - c.open, "sample_s": at - last_dep, "live": c.live}
    if kind in SHUT_KINDS:
        near = any(c.shut - MATCH_S <= at <= c.open + MATCH_S for c in closures)
        result["unscheduled"] = not near
    return result
