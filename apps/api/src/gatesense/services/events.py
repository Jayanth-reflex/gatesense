"""Shared sensor/crowd gate-event ingestion.

`handle_gate_event` is the single write path for a gate DOWN/UP/TRAIN_PASS
event. Both the HTTPS webhook (api/routers/sensor.py) and the MQTT subscriber
import this exact signature, so the persistence and notification side effects
stay identical across transports.
"""

import logging
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.models import Gate, GateEvent, SensorDevice
from gatesense.schemas import GateEventIn

logger = logging.getLogger(__name__)

_NOTIFY_MAX_AGE_S = 300


def _source_for_device(device: SensorDevice | None) -> str:
    # phone-CV rigs report kind='phone'; everything else is treated as esp32.
    if device is not None and device.kind == "phone":
        return "phone_cv"
    return "esp32"


def device_may_report(device: SensorDevice | None, gate_id: str) -> bool:
    """A device registered to one gate may only report that gate's state."""
    return device is None or not device.gate_id or device.gate_id == gate_id


async def notify_state_change(
    session: AsyncSession, gate_id: str, event: str, ts: datetime
) -> None:
    """Best-effort fan-out on a confirmed OPEN/CLOSED transition.

    Errors are logged, never raised: a notification failure must not fail
    ingestion. Events older than ``_NOTIFY_MAX_AGE_S`` are skipped — a sensor
    flushing its offline buffer must not announce "gate just closed" hours late.
    """
    aware = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
    if (datetime.now(timezone.utc) - aware).total_seconds() > _NOTIFY_MAX_AGE_S:
        return
    try:
        from gatesense.notify.dispatcher import notify_gate_closed, notify_gate_open

        if event == "DOWN":
            await notify_gate_closed(session, gate_id, aware)
        elif event == "UP":
            await notify_gate_open(session, gate_id, aware)
    except Exception:  # noqa: BLE001 - notifications are non-critical
        logger.exception("notify dispatch failed for gate=%s event=%s", gate_id, event)


async def handle_gate_event(
    session: AsyncSession, ev: GateEventIn, *, device: SensorDevice | None
) -> None:
    station_code: str | None = device.station_code if device and device.station_code else None
    if station_code is None:
        gate = await session.get(Gate, ev.gate_id)
        station_code = gate.station_code if gate is not None else None

    session.add(
        GateEvent(
            station_code=station_code,
            gate_id=ev.gate_id,
            event=ev.event,
            ts=ev.ts,
            source=_source_for_device(device),
            confidence=ev.confidence,
        )
    )

    if device is not None:
        # Re-bind to this session so heartbeat updates persist regardless of
        # which session the caller (webhook vs MQTT) fetched the device in.
        bound = await session.get(SensorDevice, device.id)
        if bound is not None:
            # Receipt time, not ev.ts: a replayed or buffered event still proves
            # the device is alive now.
            bound.last_seen = datetime.now(timezone.utc)
            if ev.battery_pct is not None:
                bound.battery_pct = ev.battery_pct

    # Commit first: the fan-out below runs its own commits and must never be
    # able to take the ground-truth event down with it.
    await session.commit()

    if ev.event in ("DOWN", "UP"):
        await notify_state_change(session, ev.gate_id, ev.event, ev.ts)
