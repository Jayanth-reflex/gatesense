from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.api.deps import get_db_session, verify_device_token
from gatesense.schemas import GateEventIn
from gatesense.services.events import device_may_report, handle_gate_event

# No /api/v1 prefix: the sensor firmware/phone POST to /webhook/sensor.
router = APIRouter(tags=["sensor"])


@router.post("/webhook/sensor")
async def sensor_webhook(
    ev: GateEventIn,
    x_device_token: str | None = Header(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> dict:
    device = await verify_device_token(session, ev.device_id, x_device_token)
    if not device_may_report(device, ev.gate_id):
        raise HTTPException(status_code=403, detail="device is not registered for this gate")
    await handle_gate_event(session, ev, device=device)
    return {"ok": True}
