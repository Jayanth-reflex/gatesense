from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.api.deps import check_rate_limit, client_ip, get_db_session, hash_device, hash_ip
from gatesense.config import get_settings
from gatesense.models import CrowdReport, Gate, GateEvent
from gatesense.schemas import CrowdReportIn, CrowdReportOut
from gatesense.services.crowd import crowd_signal
from gatesense.services.events import notify_state_change

router = APIRouter(prefix="/api/v1", tags=["reports"])


@router.post("/gates/{gate_id}/report", response_model=CrowdReportOut)
async def crowd_report(
    gate_id: str,
    body: CrowdReportIn,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> CrowdReportOut:
    settings = get_settings()

    gate = await session.get(Gate, gate_id)
    if gate is None:
        raise HTTPException(status_code=404, detail="unknown gate")

    device_hash = hash_device(body.device_id)
    ip_hash = hash_ip(client_ip(request))
    await check_rate_limit(device_hash, ip_hash)

    now = datetime.now(timezone.utc)
    session.add(
        CrowdReport(
            gate_id=gate_id,
            device_hash=device_hash,
            ip_hash=ip_hash,
            event=body.event,
            ts=now,
        )
    )
    await session.flush()  # the count below must include this report

    signal = await crowd_signal(session, gate_id, now, settings)
    confirms = signal.confirms(body.event)

    # Record (and announce) a transition once: when the threshold is reached and
    # the crowd has not already confirmed this same state. Later reports of the
    # same state only add weight; they must not mint duplicate ground-truth rows.
    transition = (
        confirms >= settings.crowd_report_min_confirms
        and signal.last_confirmed_event != body.event
    )
    if transition:
        session.add(
            GateEvent(
                station_code=gate.station_code,
                gate_id=gate_id,
                event=body.event,
                ts=now,
                source="crowd",
                confidence=0.6,
            )
        )
    await session.commit()
    if transition:
        await notify_state_change(session, gate_id, body.event, now)

    return CrowdReportOut(
        accepted=True,
        confirms_in_window=confirms,
        threshold=settings.crowd_report_min_confirms,
        retry_after_s=None,
    )
