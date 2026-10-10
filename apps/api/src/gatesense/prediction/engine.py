"""Prediction engine: pure closure math + DB-backed upcoming-closure builder.

Pure functions (``predict_closure``, ``merge_windows``, ``window_to_out``) carry
the whole testable core and touch no database. ``build_upcoming_closures`` is the
read-only DB wrapper that feeds them from schedules/live positions; it runs on
every status request, so it never writes. ``persist_predictions`` snapshots the
result on the poll cadence.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select

from gatesense.config import get_settings
from gatesense.models import (
    ClosurePrediction,
    ClosureStat,
    Gate,
    GateTrainTiming,
    LivePosition,
    Schedule,
    Train,
)
from gatesense.schemas import ClosureWindowOut
from gatesense.timetable import local_crossings, runs_on

# LOW < MEDIUM < HIGH — a merged window is only as trustworthy as its weakest part.
_CONF_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}
_CONF_TO_FLOAT = {"LOW": 0.3, "MEDIUM": 0.6, "HIGH": 0.9}
MODEL_VERSION = "v1-schedule-delay"
# A delay observation older than this is from a previous run of the train number.
_DELAY_MAX_AGE_S = 6 * 3600


def predict_closure(
    sched_dep: datetime,
    delay_min: int,
    run_time_s: int,
    p50_dur_s: int,
    p90_dur_s: int,
    gate_lead_s: int = 180,
) -> dict:
    """Pure closure prediction — see CLAUDE.md §4(b).

    cross = sched_dep + delay + run_time; the gate goes down ``gate_lead_s`` before
    the train reaches the crossing; it reopens ``p50``/``p90`` seconds after that.
    """
    cross = sched_dep + timedelta(minutes=delay_min) + timedelta(seconds=run_time_s)
    t_close = cross - timedelta(seconds=gate_lead_s)
    return {
        "predicted_close": t_close,
        "predicted_open": t_close + timedelta(seconds=p50_dur_s),
        "p90_open": t_close + timedelta(seconds=p90_dur_s),
    }


@dataclass
class Window:
    gate_id: str
    predicted_close: datetime
    predicted_open: datetime
    p90_open: datetime
    train_numbers: list[str]
    train_names: list[str]
    confidence: str
    p50_duration_s: int
    p90_duration_s: int


def _weakest(a: str, b: str) -> str:
    return a if _CONF_RANK.get(a, 0) <= _CONF_RANK.get(b, 0) else b


def _clone(w: Window) -> Window:
    return Window(
        gate_id=w.gate_id,
        predicted_close=w.predicted_close,
        predicted_open=w.predicted_open,
        p90_open=w.p90_open,
        train_numbers=list(w.train_numbers),
        train_names=list(w.train_names),
        confidence=w.confidence,
        p50_duration_s=w.p50_duration_s,
        p90_duration_s=w.p90_duration_s,
    )


def _merge_pair(cur: Window, nxt: Window) -> Window:
    close = min(cur.predicted_close, nxt.predicted_close)
    open_ = max(cur.predicted_open, nxt.predicted_open)
    p90_open = max(cur.p90_open, nxt.p90_open)
    return Window(
        gate_id=cur.gate_id,
        predicted_close=close,
        predicted_open=open_,
        p90_open=p90_open,
        train_numbers=list(cur.train_numbers) + list(nxt.train_numbers),
        train_names=list(cur.train_names) + list(nxt.train_names),
        confidence=_weakest(cur.confidence, nxt.confidence),
        p50_duration_s=int((open_ - close).total_seconds()),
        p90_duration_s=int((p90_open - close).total_seconds()),
    )


def merge_windows(windows: list[Window], merge_gap_s: int = 120) -> list[Window]:
    """Collapse back-to-back closures. Pure; never mutates the inputs.

    Windows are merged when the next one's close is within ``merge_gap_s`` of the
    running window's open (i.e. the gate barely reopens between two trains).
    """
    if not windows:
        return []
    ordered = sorted(windows, key=lambda w: w.predicted_close)
    merged: list[Window] = []
    cur = _clone(ordered[0])
    for nxt in ordered[1:]:
        gap = (nxt.predicted_close - cur.predicted_open).total_seconds()
        if gap <= merge_gap_s:
            cur = _merge_pair(cur, nxt)
        else:
            merged.append(cur)
            cur = _clone(nxt)
    merged.append(cur)
    return merged


def window_to_out(w: Window) -> ClosureWindowOut:
    return ClosureWindowOut(
        gate_id=w.gate_id,
        predicted_close=w.predicted_close,
        predicted_open=w.predicted_open,
        p90_open=w.p90_open,
        duration_s=int((w.predicted_open - w.predicted_close).total_seconds()),
        p90_duration_s=int((w.p90_open - w.predicted_close).total_seconds()),
        train_numbers=list(w.train_numbers),
        train_names=list(w.train_names),
        confidence=w.confidence,
        merged_count=len(w.train_numbers),
    )


def _ensure_aware(dt: datetime, assume: timezone = timezone.utc) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=assume)


def _runs_on(days_of_week: str | None, dt_ist: datetime) -> bool:
    return runs_on(days_of_week, dt_ist.date())


async def _latest_delays(
    session, train_numbers: list[str], now: datetime, settings
) -> dict[str, tuple[int, str]]:
    """Latest usable live delay per train -> (delay_min, confidence)."""
    if not train_numbers:
        return {}
    rows = (
        await session.execute(
            select(LivePosition.train_number, LivePosition.delay_min, LivePosition.observed_at)
            .where(LivePosition.train_number.in_(train_numbers))
            .distinct(LivePosition.train_number)
            .order_by(LivePosition.train_number, LivePosition.observed_at.desc())
        )
    ).all()
    out: dict[str, tuple[int, str]] = {}
    for train_number, delay_min, observed_at in rows:
        age = (now - _ensure_aware(observed_at)).total_seconds()
        if age > _DELAY_MAX_AGE_S:
            continue  # belongs to an earlier run of this train number
        confidence = "MEDIUM" if age <= settings.live_delay_fresh_s else "LOW"
        out[train_number] = (int(delay_min or 0), confidence)
    return out


async def build_upcoming_closures(
    session, gate_id: str, now: datetime, horizon_hours: int | None = None
) -> list[ClosureWindowOut]:
    """Fuse static schedule + live delay + learned bands into merged closure
    windows for ``gate_id`` in ``[now, now+horizon]``. Read-only and safe on an
    empty database (returns ``[]``); ``persist_predictions`` stores a snapshot."""
    settings = get_settings()
    ist = ZoneInfo(settings.timezone)
    now = _ensure_aware(now)
    horizon = horizon_hours if horizon_hours is not None else settings.poll_window_hours
    horizon_end = now + timedelta(hours=horizon)

    gate = await session.get(Gate, gate_id)
    if gate is None:
        return []

    rows = (
        await session.execute(
            select(Schedule, Train)
            .join(Train, Train.number == Schedule.train_number, isouter=True)
            .where(Schedule.station_code == gate.station_code)
        )
    ).all()
    if not rows:
        return []

    delays = await _latest_delays(session, [s.train_number for s, _ in rows], now, settings)
    timings = {
        t.train_number: t
        for t in (
            await session.execute(
                select(GateTrainTiming).where(GateTrainTiming.gate_id == gate_id)
            )
        ).scalars()
    }
    stats = {
        (s.train_type, s.hour, s.dow): (s.p50_duration_s, s.p90_duration_s)
        for s in (
            await session.execute(select(ClosureStat).where(ClosureStat.gate_id == gate_id))
        ).scalars()
    }

    def bands(train_type: str, hour: int, dow: int) -> tuple[int, int]:
        # exact bucket -> this type on any day -> any train at this hour -> defaults
        for key in ((train_type, hour, dow), (train_type, hour, 7), ("ALL", hour, 7)):
            if key in stats:
                return stats[key]
        return settings.default_p50_duration_s, settings.default_p90_duration_s

    now_ist = now.astimezone(ist)
    windows: list[Window] = []
    for sched, train in rows:
        sched_time = sched.dep or sched.arr
        if sched_time is None:
            continue
        timing = timings.get(sched.train_number)
        gate_lead_s = timing.gate_lead_s if timing else settings.default_gate_lead_s
        train_type = (train.type if train else None) or "ALL"

        for cross_ist in local_crossings(sched_time, sched.days_of_week, now_ist.date(), ist):
            # A live delay describes the run in progress, not yesterday's or
            # tomorrow's run of the same train number.
            live = delays.get(sched.train_number)
            if live is None or abs((cross_ist - now).total_seconds()) > _DELAY_MAX_AGE_S:
                delay_min, confidence = 0, "LOW"
            else:
                delay_min, confidence = live

            # Bands are mined by the hour the gate went DOWN, so look them up by
            # the predicted close time rather than the crossing time.
            close_ist = cross_ist + timedelta(minutes=delay_min) - timedelta(seconds=gate_lead_s)
            p50, p90 = bands(train_type, close_ist.hour, close_ist.weekday())

            # The schedule time is already AT the crossing, so run_time_s stays 0
            # (deviation from predict_closure's general prev-station form).
            pred = predict_closure(
                cross_ist.astimezone(timezone.utc), delay_min, 0, p50, p90, gate_lead_s
            )
            if pred["predicted_open"] < now or pred["predicted_close"] > horizon_end:
                continue
            windows.append(
                Window(
                    gate_id=gate_id,
                    predicted_close=pred["predicted_close"],
                    predicted_open=pred["predicted_open"],
                    p90_open=pred["p90_open"],
                    train_numbers=[sched.train_number],
                    train_names=[(train.name if train else None) or sched.train_number],
                    confidence=confidence,
                    p50_duration_s=p50,
                    p90_duration_s=p90,
                )
            )

    return [window_to_out(w) for w in merge_windows(windows, settings.merge_gap_s)]


async def persist_predictions(
    session, gate_id: str, windows: list[ClosureWindowOut], now: datetime
) -> int:
    """Replace this model's not-yet-started predictions for ``gate_id`` with
    ``windows``. Once a closure starts its row is left alone, so the table ends up
    holding the last prediction made before each closure — not one row per read."""
    now = _ensure_aware(now)
    await session.execute(
        delete(ClosurePrediction).where(
            ClosurePrediction.gate_id == gate_id,
            ClosurePrediction.model_version == MODEL_VERSION,
            ClosurePrediction.predicted_close >= now,
        )
    )
    upcoming = [w for w in windows if _ensure_aware(w.predicted_close) >= now]
    session.add_all(
        ClosurePrediction(
            gate_id=w.gate_id,
            train_number=w.train_numbers[0] if w.train_numbers else None,
            predicted_close=w.predicted_close,
            predicted_open=w.predicted_open,
            p50_duration_s=w.duration_s,
            p90_duration_s=w.p90_duration_s,
            confidence=_CONF_TO_FLOAT.get(w.confidence),
            model_version=MODEL_VERSION,
        )
        for w in upcoming
    )
    await session.commit()
    return len(upcoming)


def register(scheduler, session_factory) -> None:
    """Snapshot the primary gate's predictions on the poll cadence."""
    settings = get_settings()

    async def _job() -> None:
        now = datetime.now(timezone.utc)
        async with session_factory() as session:
            windows = await build_upcoming_closures(session, settings.primary_gate_id, now)
            await persist_predictions(session, settings.primary_gate_id, windows, now)

    scheduler.add_job(
        _job,
        "interval",
        seconds=settings.poll_interval_s,
        id="prediction_snapshot",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )


# --------------------------------------------------------------------------- CLI


def _fmt(dt: datetime, ist: ZoneInfo) -> str:
    return dt.astimezone(ist).strftime("%Y-%m-%d %H:%M:%S %Z")


async def _run_once() -> None:
    from gatesense.db import get_sessionmaker

    settings = get_settings()
    ist = ZoneInfo(settings.timezone)
    now = datetime.now(timezone.utc)
    async with get_sessionmaker()() as session:
        windows = await build_upcoming_closures(session, settings.primary_gate_id, now)
        await persist_predictions(session, settings.primary_gate_id, windows, now)
    if not windows:
        print(
            f"No upcoming closures for {settings.primary_gate_id} "
            f"in the next {settings.poll_window_hours}h (as of {_fmt(now, ist)})."
        )
        return
    print(f"Upcoming closures for {settings.primary_gate_id} (as of {_fmt(now, ist)}):")
    for w in windows:
        trains = ", ".join(w.train_numbers) or "?"
        print(
            f"  close {_fmt(w.predicted_close, ist)} -> open {_fmt(w.predicted_open, ist)} "
            f"({w.duration_s // 60}m, up to {(w.p90_duration_s or w.duration_s) // 60}m) "
            f"[{w.confidence}] trains={trains} merged={w.merged_count}"
        )


def _demo() -> None:
    settings = get_settings()
    ist = ZoneInfo(settings.timezone)

    print("== predict_closure (delayed train) ==")
    sched = datetime(2026, 7, 12, 14, 0, tzinfo=ist).astimezone(timezone.utc)
    on_time = predict_closure(sched, 0, 0, 300, 540, gate_lead_s=180)
    late = predict_closure(sched, 7, 0, 300, 540, gate_lead_s=180)
    print(f"  scheduled crossing : {_fmt(sched, ist)}")
    print(f"  on-time close/open : {_fmt(on_time['predicted_close'], ist)} / "
          f"{_fmt(on_time['predicted_open'], ist)}")
    print(f"  +7 min late  close : {_fmt(late['predicted_close'], ist)} / "
          f"{_fmt(late['predicted_open'], ist)}  (shifted 7m)")

    print("\n== merge_windows (two back-to-back closures) ==")
    t = datetime(2026, 7, 12, 17, 4, tzinfo=ist).astimezone(timezone.utc)
    w1 = Window("LC-250", t, t + timedelta(seconds=180), t + timedelta(seconds=300),
                ["47234"], ["MMTS BMO-MED"], "MEDIUM", 180, 300)
    w2 = Window("LC-250", t + timedelta(seconds=240), t + timedelta(seconds=420),
                t + timedelta(seconds=540), ["12760"], ["EXP"], "HIGH", 180, 300)
    merged = merge_windows([w1, w2], settings.merge_gap_s)
    print(f"  inputs: 2 windows 60s apart (merge_gap_s={settings.merge_gap_s})")
    for m in merged:
        out = window_to_out(m)
        print(
            f"  -> close {_fmt(out.predicted_close, ist)} open {_fmt(out.predicted_open, ist)} "
            f"[{out.confidence}] trains={out.train_numbers} merged_count={out.merged_count}"
        )
    assert len(merged) == 1 and merged[0].train_numbers == ["47234", "12760"]
    print("  merged into 1 window (weakest confidence MEDIUM). OK")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="GateSense prediction engine")
    parser.add_argument("--once", action="store_true", help="build closures for the primary gate")
    parser.add_argument("--demo", action="store_true", help="run pure-logic demo (no DB)")
    args = parser.parse_args(argv)
    if args.demo:
        _demo()
    elif args.once:
        asyncio.run(_run_once())
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
