"""Synthetic-day simulator CLI. See ``gatesense.sim`` package docstring for the
three modes. Run: ``python -m gatesense.sim.replay_day [flags]``."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.config import Settings, get_settings
from gatesense.db import dispose_engine, get_sessionmaker
from gatesense.models import GateEvent, Schedule, SensorDevice
from gatesense.schemas import ClosureWindowOut, GateEventIn
from gatesense.timetable import runs_on

# The sim device is a fixed, well-known identity so the same rows/token survive
# repeated runs. Token scheme matches the webhook check: sha256 hexdigest.
SIM_DEVICE_ID = "sim-esp32-lc250"
SIM_RAW_TOKEN = "sim-token-lc250"
SIM_SOURCE = "sim"

WEBHOOK_URL = "http://localhost:8000/webhook/sensor"

# Freight/maintenance clusters (minutes since local midnight): 02:40-03:10 and
# 13:30-14:00 — the recurring unscheduled bands local residents report.
_FREIGHT_MORNING = (2 * 60 + 40, 3 * 60 + 10)
_FREIGHT_AFTERNOON = (13 * 60 + 30, 14 * 60)

_CLOSURE_MIN_S = 240
_CLOSURE_MAX_S = 540


# --------------------------------------------------------------------------- #
# Pure generation (no DB, no wall-clock except the caller's choice of dates)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class SimEvent:
    """One sensor edge. ``ts`` is UTC/tz-aware; ``train_number``/``kind`` are
    internal only (gate_events has no train column)."""

    ts: datetime
    event: str  # DOWN | TRAIN_PASS | UP
    train_number: str | None
    kind: str  # scheduled | freight


def _closure_events(
    cross_utc: datetime, lead_s: int, duration_s: int, train_number: str | None, kind: str
) -> list[SimEvent]:
    """DOWN at cross-lead, TRAIN_PASS at cross, UP at DOWN+duration."""
    down = cross_utc - timedelta(seconds=lead_s)
    up = down + timedelta(seconds=duration_s)
    return [
        SimEvent(down, "DOWN", train_number, kind),
        SimEvent(cross_utc, "TRAIN_PASS", train_number, kind),
        SimEvent(up, "UP", train_number, kind),
    ]


def _local_dt(d: date, minutes: int, seconds: int, tz: ZoneInfo) -> datetime:
    return (datetime.combine(d, time(0, 0), tzinfo=tz) + timedelta(minutes=minutes, seconds=seconds)).astimezone(
        timezone.utc
    )


def _freight_events(d: date, rng: random.Random, settings: Settings, tz: ZoneInfo) -> list[SimEvent]:
    """4-6 unscheduled closures: split across the two clusters plus 1-2 random."""
    n_total = rng.randint(4, 6)
    n_random = rng.randint(1, 2)
    n_cluster = n_total - n_random
    n_morning = (n_cluster + 1) // 2
    n_afternoon = n_cluster - n_morning

    events: list[SimEvent] = []

    def add(minute: int):
        cross = _local_dt(d, minute, rng.randint(0, 59), tz)
        dur = rng.randint(_CLOSURE_MIN_S, _CLOSURE_MAX_S)
        events.extend(_closure_events(cross, settings.default_gate_lead_s, dur, None, "freight"))

    for _ in range(n_morning):
        add(rng.randint(*_FREIGHT_MORNING))
    for _ in range(n_afternoon):
        add(rng.randint(*_FREIGHT_AFTERNOON))
    for _ in range(n_random):
        add(rng.randint(0, 24 * 60 - 1))
    return events


def generate_events_for_day(
    schedule_rows, d: date, seed: int, inject_freight: bool, settings: Settings
) -> list[SimEvent]:
    """All sensor events for one calendar date, sorted by timestamp.

    ``schedule_rows`` is an iterable of ``(train_number, arr, dep, days_of_week)``.
    The RNG is derived from ``(seed, date)`` so each day is reproducible and
    independent of iteration order / number of days requested."""
    rng = random.Random(f"{seed}:{d.toordinal()}")
    tz = ZoneInfo(settings.timezone)
    events: list[SimEvent] = []

    for train_number, arr, dep, dow in schedule_rows:
        cross_time = dep if dep is not None else arr
        if cross_time is None:
            continue
        if not runs_on(dow, d):
            continue
        cross_utc = datetime.combine(d, cross_time, tzinfo=tz).astimezone(timezone.utc)
        dur = rng.randint(_CLOSURE_MIN_S, _CLOSURE_MAX_S)
        events.extend(
            _closure_events(cross_utc, settings.default_gate_lead_s, dur, train_number, "scheduled")
        )

    if inject_freight:
        events.extend(_freight_events(d, rng, settings, tz))

    events.sort(key=lambda e: e.ts)
    return events


# --------------------------------------------------------------------------- #
# DB helpers
# --------------------------------------------------------------------------- #
async def ensure_sim_device(session: AsyncSession) -> str:
    """Upsert the fixed sim sensor device; return its RAW token.

    token_hash = sha256(raw).hexdigest(), matching the API webhook check.
    Caller is responsible for committing."""
    settings = get_settings()
    await session.merge(
        SensorDevice(
            id=SIM_DEVICE_ID,
            gate_id=settings.primary_gate_id,
            station_code=settings.station_code,
            kind="esp32",
            token_hash=hashlib.sha256(SIM_RAW_TOKEN.encode()).hexdigest(),
            last_seen=datetime.now(timezone.utc),
            fw_version="sim-1.0",
        )
    )
    return SIM_RAW_TOKEN


async def _load_schedule_rows(session: AsyncSession, settings: Settings):
    result = await session.execute(
        select(Schedule.train_number, Schedule.arr, Schedule.dep, Schedule.days_of_week)
        .where(Schedule.station_code == settings.station_code)
        .order_by(Schedule.train_number)
    )
    return result.all()


# --------------------------------------------------------------------------- #
# Mode 2: instant backfill
# --------------------------------------------------------------------------- #
async def run_backfill(args: argparse.Namespace, settings: Settings) -> None:
    tz = ZoneInfo(settings.timezone)
    today = datetime.now(tz).date()
    yesterday = today - timedelta(days=1)
    start = yesterday - timedelta(days=args.days - 1)
    dates = [start + timedelta(days=i) for i in range(args.days)]

    async with get_sessionmaker()() as session:
        schedule_rows = await _load_schedule_rows(session, settings)
        if not schedule_rows and not args.inject_freight:
            print(
                "[backfill] schedules table is empty and --inject-freight not set: "
                "nothing to generate."
            )

        rows: list[dict] = []
        for d in dates:
            for ev in generate_events_for_day(
                schedule_rows, d, args.seed, args.inject_freight, settings
            ):
                rows.append(
                    {
                        "station_code": settings.station_code,
                        "gate_id": settings.primary_gate_id,
                        "event": ev.event,
                        "ts": ev.ts,
                        "source": SIM_SOURCE,
                        "confidence": ev.train_number is None and 0.9 or 1.0,
                    }
                )

        if rows:
            await session.execute(insert(GateEvent), rows)
            await session.commit()

        print(
            f"[backfill] wrote {len(rows)} gate_events (source='{SIM_SOURCE}') "
            f"across {args.days} day(s) {dates[0]}..{dates[-1]} "
            f"freight={'on' if args.inject_freight else 'off'}"
        )

        if rows:
            cnt, mn, mx = (
                await session.execute(
                    select(
                        func.count(GateEvent.id),
                        func.min(GateEvent.ts),
                        func.max(GateEvent.ts),
                    ).where(GateEvent.source == SIM_SOURCE)
                )
            ).one()
            print(f"[backfill] db now holds {cnt} sim gate_events; ts range {mn} .. {mx}")


# --------------------------------------------------------------------------- #
# Mode 3: announce one synthetic imminent closure
# --------------------------------------------------------------------------- #
async def run_inject_closure(args: argparse.Namespace, settings: Settings) -> None:
    """Push a fake "closing in 2 minutes" window through the real dispatcher, so
    web push / Telegram delivery and dedup can be exercised without waiting for a
    train. Running it twice inside the same 5-minute bucket delivers once."""
    from gatesense.notify.dispatcher import notify_upcoming_closure

    now = datetime.now(timezone.utc)
    window = ClosureWindowOut(
        gate_id=settings.primary_gate_id,
        predicted_close=now + timedelta(minutes=2),
        predicted_open=now + timedelta(minutes=7),
        p90_open=now + timedelta(minutes=2, seconds=settings.default_p90_duration_s),
        duration_s=300,
        p90_duration_s=settings.default_p90_duration_s,
        confidence="MEDIUM",
    )
    async with get_sessionmaker()() as session:
        sent = await notify_upcoming_closure(session, window)
    print(
        f"[inject-closure] gate={window.gate_id} close={window.predicted_close.isoformat()} "
        f"-> delivered {sent} notification(s)"
    )


# --------------------------------------------------------------------------- #
# Mode 1: live replay
# --------------------------------------------------------------------------- #
def _payload(ev: SimEvent, settings: Settings) -> GateEventIn:
    return GateEventIn(
        device_id=SIM_DEVICE_ID,
        gate_id=settings.primary_gate_id,
        event=ev.event,
        ts=ev.ts,
        confidence=1.0,
        battery_pct=95,
    )


async def _send_http(client: httpx.AsyncClient, ev: SimEvent, token: str, settings: Settings) -> None:
    payload = _payload(ev, settings)
    try:
        resp = await client.post(
            WEBHOOK_URL,
            json=payload.model_dump(mode="json"),
            headers={"X-Device-Token": token},
        )
        print(f"[live] {ev.ts.isoformat()} {ev.event:<10} ({ev.kind}) -> HTTP {resp.status_code}")
    except httpx.HTTPError as exc:
        print(f"[live] {ev.ts.isoformat()} {ev.event:<10} ({ev.kind}) -> HTTP ERROR {exc!r}")


async def _send_mqtt(client, ev: SimEvent, token: str, settings: Settings) -> None:
    data = _payload(ev, settings).model_dump(mode="json")
    data["token"] = token
    topic = f"{settings.mqtt_topic_prefix}/{settings.station_code}/{settings.primary_gate_id}/event"
    info = client.publish(topic, json.dumps(data), qos=1)
    print(f"[live] {ev.ts.isoformat()} {ev.event:<10} ({ev.kind}) -> MQTT {topic} rc={info.rc}")


def _mqtt_connect(settings: Settings):
    import paho.mqtt.client as mqtt

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="gatesense-sim")
    if settings.mqtt_user:
        client.username_pw_set(settings.mqtt_user, settings.mqtt_password)
    client.connect(settings.mqtt_host, settings.mqtt_port, keepalive=60)
    client.loop_start()
    return client


async def _replay(events: list[SimEvent], sim_start: datetime, speed: float, send) -> None:
    """Emit events, sleeping so replay tracks simulated time scaled by ``speed``
    (60 => 1 real second per simulated minute). ``speed<=0`` fires immediately."""
    loop = asyncio.get_running_loop()
    real_start = loop.time()
    for ev in events:
        if speed and speed > 0:
            target = real_start + (ev.ts - sim_start).total_seconds() / speed
            delay = target - loop.time()
            if delay > 0:
                await asyncio.sleep(delay)
        await send(ev)


async def run_live(args: argparse.Namespace, settings: Settings) -> None:
    tz = ZoneInfo(settings.timezone)
    today = datetime.now(tz).date()

    async with get_sessionmaker()() as session:
        token = await ensure_sim_device(session)
        await session.commit()
        schedule_rows = await _load_schedule_rows(session, settings)

    if not schedule_rows and not args.inject_freight:
        print(
            "[live] schedules table is empty and --inject-freight not set: "
            "no events to replay."
        )

    events: list[SimEvent] = []
    for i in range(args.days):
        events.extend(
            generate_events_for_day(
                schedule_rows, today + timedelta(days=i), args.seed, args.inject_freight, settings
            )
        )

    now = datetime.now(timezone.utc)
    if args.speed and args.speed > 0:
        events = [e for e in events if e.ts >= now]
    events.sort(key=lambda e: e.ts)

    print(
        f"[live] replaying {len(events)} events over {args.days} day(s) "
        f"via {args.transport} at speed x{args.speed} "
        f"freight={'on' if args.inject_freight else 'off'}"
    )
    if not events:
        return

    if args.transport == "http":
        async with httpx.AsyncClient(timeout=10.0) as client:
            await _replay(events, now, args.speed, lambda ev: _send_http(client, ev, token, settings))
    else:
        client = _mqtt_connect(settings)
        try:

            async def send(ev: SimEvent) -> None:
                await _send_mqtt(client, ev, token, settings)

            await _replay(events, now, args.speed, send)
        finally:
            client.loop_stop()
            client.disconnect()


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m gatesense.sim.replay_day",
        description="GateSense synthetic-day simulator.",
    )
    p.add_argument("--days", type=int, default=1, help="number of days to generate (default 1)")
    p.add_argument(
        "--speed",
        type=float,
        default=60.0,
        help="live replay speed; 60 = 1 real second per simulated minute (default 60)",
    )
    p.add_argument("--transport", choices=["http", "mqtt"], default="http")
    p.add_argument("--inject-freight", action="store_true", help="add unscheduled freight closures")
    p.add_argument(
        "--backfill", action="store_true", help="instant DB backfill for N days ending yesterday"
    )
    p.add_argument(
        "--inject-closure",
        action="store_true",
        help="send one synthetic closing-soon notification and exit",
    )
    p.add_argument("--seed", type=int, default=42, help="RNG seed (default 42)")
    return p


async def _amain(args: argparse.Namespace) -> None:
    settings = get_settings()
    try:
        if args.inject_closure:
            await run_inject_closure(args, settings)
        elif args.backfill:
            await run_backfill(args, settings)
        else:
            await run_live(args, settings)
    finally:
        await dispose_engine()


def main(argv: list[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)
    if args.days < 1:
        _build_parser().error("--days must be >= 1")
    asyncio.run(_amain(args))


if __name__ == "__main__":
    main()
