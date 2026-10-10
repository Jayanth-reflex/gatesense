"""Nightly pattern-mining job (M9).

Turns raw ``gate_events`` ground truth into the aggregates the UI reads:
  * ``closure_stats`` — P50/P90 closure durations and closures-per-hour per
    (train_type x hour x dow) bucket, so the app can say "usually closes ~4x/hr,
    ~5 min each, up to 9".
  * ``gate_train_timing.gate_lead_s`` — refined per train from DOWN->TRAIN_PASS
    deltas once enough samples exist.
  * ``unscheduled_slots`` — recurring freight/maintenance windows discovered from
    closures that match no scheduled passenger train (the only way freight,
    invisible in every public API, becomes visible).

Pairing and time-of-day clustering are pure functions so they unit-test without a
database.
"""

from __future__ import annotations

import argparse
import asyncio
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.config import get_settings
from gatesense.db import get_sessionmaker
from gatesense.models import (
    ClosureStat,
    Gate,
    GateEvent,
    GateTrainTiming,
    Schedule,
    Train,
    UnscheduledSlot,
)
from gatesense.timetable import local_crossings

MIN_CLOSURE_S = 20
MAX_CLOSURE_S = 45 * 60
CORRELATE_TOLERANCE_S = 12 * 60
CLUSTER_GAP_MIN = 20
MIN_SLOT_OBS = 3
# A recurring slot must show up on at least this share of observed days;
# otherwise a handful of one-off movements that happen to fall close together
# on the clock would be reported as a pattern.
MIN_SLOT_DAY_SHARE = 0.25
MIN_LEAD_SAMPLES = 5
SENSOR_SOURCES = ("esp32", "phone_cv", "sim", "crowd")


@dataclass
class Closure:
    down_ts: datetime
    up_ts: datetime
    train_pass_ts: datetime | None = None

    @property
    def duration_s(self) -> float:
        return (self.up_ts - self.down_ts).total_seconds()


def pair_closures(events: list[tuple[datetime, str]]) -> list[Closure]:
    """Pair each DOWN with the next UP into a closure interval. Pure.

    ``events`` is (ts, event) tuples for ONE gate. Rules: first DOWN opens an
    interval; duplicate DOWNs before an UP are ignored (the first wins); a
    TRAIN_PASS while open is attached; an UP with no open DOWN is dropped;
    intervals outside [MIN_CLOSURE_S, MAX_CLOSURE_S] are discarded as junk.
    """
    events = sorted(events, key=lambda e: e[0])
    closures: list[Closure] = []
    open_down: datetime | None = None
    pass_ts: datetime | None = None
    for ts, ev in events:
        if ev == "DOWN":
            if open_down is None:
                open_down = ts
                pass_ts = None
        elif ev == "TRAIN_PASS":
            if open_down is not None and pass_ts is None:
                pass_ts = ts
        elif ev == "UP":
            if open_down is not None:
                dur = (ts - open_down).total_seconds()
                if MIN_CLOSURE_S <= dur <= MAX_CLOSURE_S:
                    closures.append(Closure(open_down, ts, pass_ts))
                open_down = None
                pass_ts = None
    return closures


def cluster_minutes(minutes: list[int], gap_min: int = CLUSTER_GAP_MIN) -> list[list[int]]:
    """Split a sorted list of minutes-since-midnight into clusters wherever the
    gap between consecutive values exceeds ``gap_min``. Pure."""
    if not minutes:
        return []
    ordered = sorted(minutes)
    clusters: list[list[int]] = [[ordered[0]]]
    for m in ordered[1:]:
        if m - clusters[-1][-1] > gap_min:
            clusters.append([m])
        else:
            clusters[-1].append(m)
    return clusters


def _p(values: list[float], q: float) -> int:
    """Percentile with linear interpolation; robust for tiny samples."""
    if not values:
        return 0
    if len(values) == 1:
        return int(round(values[0]))
    ordered = sorted(values)
    idx = q * (len(ordered) - 1)
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    frac = idx - lo
    return int(round(ordered[lo] + (ordered[hi] - ordered[lo]) * frac))


async def mine(
    session: AsyncSession, gate_id: str | None = None, now: datetime | None = None
) -> dict:
    settings = get_settings()
    ist = ZoneInfo(settings.timezone)
    gate_id = gate_id or settings.primary_gate_id
    gate = await session.get(Gate, gate_id)
    if gate is None:
        return {"gate_id": gate_id, "error": "unknown gate"}

    events = (
        (
            await session.execute(
                select(GateEvent.ts, GateEvent.event)
                .where(GateEvent.gate_id == gate_id)
                .where(GateEvent.source.in_(SENSOR_SOURCES))
                .order_by(GateEvent.ts)
            )
        )
        .all()
    )
    closures = pair_closures([(ts, ev) for ts, ev in events])

    # Schedules at this gate's station, for correlating closures to trains.
    sched_rows = (
        await session.execute(
            select(Schedule, Train)
            .join(Train, Train.number == Schedule.train_number, isouter=True)
            .where(Schedule.station_code == gate.station_code)
        )
    ).all()

    def train_type_for(down_ts: datetime) -> str | None:
        down_ist = down_ts.astimezone(ist)
        best: tuple[float, str] | None = None
        for sched, train in sched_rows:
            sched_time = sched.dep or sched.arr
            if sched_time is None:
                continue
            # Neighbouring days too: a 00:02 train explains a 23:58 closure.
            for cross_ist in local_crossings(
                sched_time, sched.days_of_week, down_ist.date(), ist
            ):
                diff = abs((cross_ist - down_ist).total_seconds())
                if diff <= CORRELATE_TOLERANCE_S and (best is None or diff < best[0]):
                    best = (diff, (train.type if train and train.type else "EXP"))
        return best[1] if best else None

    # bucket[(train_type, hour, dow)] -> closure durations
    buckets: dict[tuple[str, int, int], list[float]] = defaultdict(list)
    # Days the gate was observed at all — the denominator for closures-per-hour.
    # Dividing by only the days a bucket saw a closure would report a slot that
    # fires one day in ten as "once an hour".
    observed_days: set = set()
    observed_days_by_dow: dict[int, set] = defaultdict(set)
    lead_samples: dict[str, list[float]] = defaultdict(list)
    unmatched_minutes: list[int] = []
    unmatched_days: dict[int, set] = defaultdict(set)
    unmatched_durations: list[float] = []
    labeled = 0

    for c in closures:
        down_ist = c.down_ts.astimezone(ist)
        hour = down_ist.hour
        dow = down_ist.weekday()
        day_key = down_ist.date()
        observed_days.add(day_key)
        observed_days_by_dow[dow].add(day_key)
        ttype = train_type_for(c.down_ts)

        for tt in ({ttype, "ALL"} if ttype else {"ALL"}):
            for d in (dow, 7):
                buckets[(tt, hour, d)].append(c.duration_s)

        if ttype:
            labeled += 1
            if c.train_pass_ts is not None:
                lead_samples[ttype].append((c.train_pass_ts - c.down_ts).total_seconds())
        else:
            minute = down_ist.hour * 60 + down_ist.minute
            unmatched_minutes.append(minute)
            unmatched_days[minute].add(day_key)
            unmatched_durations.append(c.duration_s)

    # Upsert closure_stats.
    computed_at = (now or datetime.now(ist)).astimezone(ist)
    stats_written = 0
    for (tt, hour, dow), durs in buckets.items():
        n_days = max(1, len(observed_days if dow == 7 else observed_days_by_dow[dow]))
        stmt = (
            pg_insert(ClosureStat)
            .values(
                gate_id=gate_id,
                train_type=tt,
                hour=hour,
                dow=dow,
                p50_duration_s=_p(durs, 0.5),
                p90_duration_s=_p(durs, 0.9),
                closures_per_hour=round(len(durs) / n_days, 2),
                sample_n=len(durs),
                computed_at=computed_at,
            )
            .on_conflict_do_update(
                index_elements=["gate_id", "train_type", "hour", "dow"],
                set_={
                    "p50_duration_s": _p(durs, 0.5),
                    "p90_duration_s": _p(durs, 0.9),
                    "closures_per_hour": round(len(durs) / n_days, 2),
                    "sample_n": len(durs),
                    "computed_at": computed_at,
                },
            )
        )
        await session.execute(stmt)
        stats_written += 1

    # Refine gate_lead_s per train type (needs enough samples).
    leads_updated = 0
    for ttype, samples in lead_samples.items():
        if len(samples) < MIN_LEAD_SAMPLES:
            continue
        median_lead = int(statistics.median(samples))
        rows = (
            await session.execute(
                select(GateTrainTiming, Train)
                .join(Train, Train.number == GateTrainTiming.train_number)
                .where(GateTrainTiming.gate_id == gate_id)
                .where(Train.type == ttype)
            )
        ).all()
        for timing, _train in rows:
            timing.gate_lead_s = median_lead
            timing.updated_at = computed_at
            leads_updated += 1

    # Freight-slot detection from unmatched closures.
    await session.execute(delete(UnscheduledSlot).where(UnscheduledSlot.gate_id == gate_id))
    slots_written = 0
    for cluster in cluster_minutes(unmatched_minutes):
        days = set()
        for m in cluster:
            days |= unmatched_days.get(m, set())
        min_days = max(2, math.ceil(MIN_SLOT_DAY_SHARE * len(observed_days)))
        if len(cluster) < MIN_SLOT_OBS or len(days) < min_days:
            continue
        start_min = min(cluster)
        median_dur_min = int(statistics.median(unmatched_durations) // 60) if unmatched_durations else 5
        end_min = min(max(cluster) + max(1, median_dur_min), 24 * 60 - 1)
        dow_mask = 0
        for d in days:
            dow_mask |= 1 << d.weekday()
        label = (
            f"unscheduled train often ~{start_min // 60:02d}:{start_min % 60:02d}"
            f"–{end_min // 60:02d}:{end_min % 60:02d}"
        )
        session.add(
            UnscheduledSlot(
                gate_id=gate_id,
                start_min=start_min,
                end_min=end_min,
                dow_mask=dow_mask or 127,
                # mean occurrences per observed day (0.1 = about one day in ten)
                frequency=round(len(cluster) / max(1, len(observed_days)), 2),
                last_seen=computed_at,
                label=label,
            )
        )
        slots_written += 1

    await session.commit()
    return {
        "gate_id": gate_id,
        "closures": len(closures),
        "labeled": labeled,
        "unmatched": len(unmatched_minutes),
        "stats_buckets": stats_written,
        "leads_updated": leads_updated,
        "unscheduled_slots": slots_written,
    }


def register(scheduler, session_factory) -> None:
    """Register the nightly cron job (IST) on the integrator's scheduler."""
    settings = get_settings()

    async def _job() -> None:
        async with session_factory() as session:
            await mine(session)

    scheduler.add_job(
        _job,
        "cron",
        hour=settings.pattern_mining_hour,
        minute=settings.pattern_mining_minute,
        timezone=settings.timezone,
        id="pattern_mining",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="GateSense pattern mining")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--gate", default=None)
    args = parser.parse_args()

    async def _run() -> None:
        async with get_sessionmaker()() as session:
            summary = await mine(session, gate_id=args.gate)
        print(summary)

    asyncio.run(_run())


if __name__ == "__main__":
    main()
