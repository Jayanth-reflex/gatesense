import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.api.deps import get_db_session
from gatesense.config import get_settings
from gatesense.models import Gate, SensorDevice, UnscheduledSlot
from gatesense.schemas import (
    ClosureWindowOut,
    GateOut,
    GateStatusOut,
    UnscheduledSlotOut,
)

router = APIRouter(prefix="/api/v1", tags=["gates"])

_WINDOW_RE = re.compile(r"^\s*(\d+)\s*([hm])\s*$", re.IGNORECASE)
_MAX_HORIZON_H = 12.0


def _parse_window(window: str | None) -> float:
    """'2h' -> 2.0, '90m' -> 1.5, '45m' -> 0.75. Default 2h, capped at 12h."""
    if not window:
        return 2.0
    m = _WINDOW_RE.match(window)
    if not m:
        return 2.0
    value, unit = int(m.group(1)), m.group(2).lower()
    hours = float(value) if unit == "h" else value / 60.0
    if hours <= 0:
        return 2.0
    return min(hours, _MAX_HORIZON_H)


async def _require_gate(session: AsyncSession, gate_id: str) -> Gate:
    gate = await session.get(Gate, gate_id)
    if gate is None:
        raise HTTPException(status_code=404, detail=f"unknown gate {gate_id}")
    return gate


async def _sensor_online(session: AsyncSession, gate_id: str, now: datetime) -> bool:
    settings = get_settings()
    fresh_after = now - timedelta(seconds=settings.sensor_stale_s)
    devices = (
        (await session.execute(select(SensorDevice).where(SensorDevice.gate_id == gate_id)))
        .scalars()
        .all()
    )
    return any(d.last_seen is not None and d.last_seen >= fresh_after for d in devices)


@router.get("/gates", response_model=list[GateOut])
async def list_gates(session: AsyncSession = Depends(get_db_session)) -> list[GateOut]:
    rows = (await session.execute(select(Gate).order_by(Gate.gate_id))).scalars().all()
    return [
        GateOut(
            gate_id=g.gate_id,
            station_code=g.station_code,
            name=g.name,
            lat=g.lat,
            lon=g.lon,
            is_primary=g.is_primary,
        )
        for g in rows
    ]


@router.get("/gates/{gate_id}/status", response_model=GateStatusOut)
async def gate_status(
    gate_id: str, session: AsyncSession = Depends(get_db_session)
) -> GateStatusOut:
    await _require_gate(session, gate_id)
    now = datetime.now(timezone.utc)

    # Prediction package is built in parallel — import lazily so import-time never breaks.
    from gatesense.prediction.state_machine import resolve_gate_status

    status = await resolve_gate_status(session, gate_id, now)
    status.sensor_online = await _sensor_online(session, gate_id, now)
    return status


@router.get("/gates/{gate_id}/closures", response_model=list[ClosureWindowOut])
async def gate_closures(
    gate_id: str,
    window: str = Query(default="2h"),
    session: AsyncSession = Depends(get_db_session),
) -> list[ClosureWindowOut]:
    await _require_gate(session, gate_id)
    now = datetime.now(timezone.utc)
    horizon_hours = _parse_window(window)

    from gatesense.prediction.engine import build_upcoming_closures

    return await build_upcoming_closures(session, gate_id, now, horizon_hours=horizon_hours)


@router.get("/gates/{gate_id}/patterns")
async def gate_patterns(
    gate_id: str,
    hour: int | None = Query(default=None, ge=0, le=23),
    dow: int | None = Query(default=None, ge=0, le=7),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    await _require_gate(session, gate_id)

    from gatesense.prediction.bands import usual_pattern

    patterns = await usual_pattern(session, gate_id, hour=hour, dow=dow)

    slots = (
        (await session.execute(select(UnscheduledSlot).where(UnscheduledSlot.gate_id == gate_id)))
        .scalars()
        .all()
    )
    unscheduled = [
        UnscheduledSlotOut(
            gate_id=s.gate_id,
            start_min=s.start_min,
            end_min=s.end_min,
            dow_mask=s.dow_mask,
            frequency=s.frequency,
            label=s.label,
        )
        for s in slots
    ]
    return {"patterns": patterns, "unscheduled": unscheduled}
