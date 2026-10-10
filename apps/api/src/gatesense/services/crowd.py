"""Crowd-report counting — the one definition of "how many people confirmed it".

Both the report endpoint (deciding whether a report tips the gate into a
confirmed state) and the status resolver (deciding what to show) call
``crowd_signal``, so they can never disagree.

A confirmed crowd transition is stored as a ``gate_events`` row with
``source='crowd'``. That row is also an epoch: once the crowd has confirmed the
gate OPEN, earlier CLOSED reports stop counting, and vice versa. Without it a
reopened gate would stay CLOSED until every old report aged out of the TTL.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.config import Settings
from gatesense.models import CrowdReport, GateEvent

_OPPOSITE = {"DOWN": "UP", "UP": "DOWN"}


@dataclass(frozen=True)
class CrowdSignal:
    down_confirms: int
    up_confirms: int
    down_last_ts: datetime | None
    up_last_ts: datetime | None
    # Latest confirmed crowd transition inside the TTL window, if any.
    last_confirmed_event: str | None

    def confirms(self, event: str) -> int:
        return self.down_confirms if event == "DOWN" else self.up_confirms


async def _count(
    session: AsyncSession,
    gate_id: str,
    event: str,
    cutoff: datetime,
    after: datetime | None,
    require_distinct_ips: bool,
) -> tuple[int, datetime | None]:
    stmt = select(
        func.count(distinct(CrowdReport.device_hash)),
        func.count(distinct(CrowdReport.ip_hash)),
        func.count(distinct(CrowdReport.device_hash)).filter(CrowdReport.ip_hash.is_(None)),
        func.max(CrowdReport.ts),
    ).where(
        CrowdReport.gate_id == gate_id,
        CrowdReport.event == event,
        CrowdReport.ts >= cutoff,
    )
    if after is not None:
        stmt = stmt.where(CrowdReport.ts > after)
    devices, ips, devices_without_ip, last_ts = (await session.execute(stmt)).one()
    confirms = min(devices, ips + devices_without_ip) if require_distinct_ips else devices
    return int(confirms), last_ts


async def crowd_signal(
    session: AsyncSession, gate_id: str, now: datetime, settings: Settings
) -> CrowdSignal:
    cutoff = now - timedelta(seconds=settings.crowd_report_ttl_s)

    last = (
        await session.execute(
            select(GateEvent.event, GateEvent.ts)
            .where(
                GateEvent.gate_id == gate_id,
                GateEvent.source == "crowd",
                GateEvent.event.in_(("DOWN", "UP")),
                GateEvent.ts >= cutoff,
            )
            .order_by(GateEvent.ts.desc())
            .limit(1)
        )
    ).first()

    counts: dict[str, tuple[int, datetime | None]] = {}
    for event in ("DOWN", "UP"):
        # Reports of `event` only count from the moment the crowd last confirmed
        # the opposite state.
        after = last.ts if last is not None and last.event == _OPPOSITE[event] else None
        counts[event] = await _count(
            session, gate_id, event, cutoff, after, settings.crowd_require_distinct_ips
        )

    return CrowdSignal(
        down_confirms=counts["DOWN"][0],
        up_confirms=counts["UP"][0],
        down_last_ts=counts["DOWN"][1],
        up_last_ts=counts["UP"][1],
        last_confirmed_event=last.event if last is not None else None,
    )
