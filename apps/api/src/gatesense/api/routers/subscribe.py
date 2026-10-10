from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.api.deps import get_db_session
from gatesense.models import Subscription
from gatesense.schemas import SubscribeIn
from gatesense.schemas.api import SubscribeOut

router = APIRouter(prefix="/api/v1", tags=["subscribe"])


def _quiet_hours(body: SubscribeIn) -> Range | None:
    start, end = body.quiet_hours_start, body.quiet_hours_end
    if start is None or end is None or start == end:
        return None
    # Postgres ranges cannot wrap, so an overnight window (22 -> 6) is stored with
    # its end past midnight: [22, 30). dispatcher.in_quiet_hours reads it back.
    if end < start:
        end += 24
    return Range(start, end, bounds="[)")


@router.post("/subscribe", response_model=SubscribeOut)
async def subscribe(
    body: SubscribeIn, session: AsyncSession = Depends(get_db_session)
) -> SubscribeOut:
    quiet = _quiet_hours(body)

    if body.channel == "webpush":
        if body.subscription is None:
            raise HTTPException(status_code=422, detail="webpush requires a subscription")
        sub = body.subscription
        existing = (
            await session.execute(
                select(Subscription).where(Subscription.endpoint == sub.endpoint)
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = Subscription(channel="webpush", endpoint=sub.endpoint)
            session.add(existing)
        existing.p256dh = sub.keys.p256dh
        existing.auth = sub.keys.auth
        existing.gate_id = body.gate_id
        existing.quiet_hours = quiet
    else:  # telegram
        if not body.telegram_chat_id:
            raise HTTPException(status_code=422, detail="telegram requires telegram_chat_id")
        existing = (
            await session.execute(
                select(Subscription).where(
                    Subscription.channel == "telegram",
                    Subscription.telegram_chat_id == body.telegram_chat_id,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = Subscription(channel="telegram", telegram_chat_id=body.telegram_chat_id)
            session.add(existing)
        existing.gate_id = body.gate_id
        existing.quiet_hours = quiet

    await session.commit()
    await session.refresh(existing)
    return SubscribeOut(id=existing.id, channel=existing.channel, gate_id=existing.gate_id)


@router.delete("/subscribe", status_code=204)
async def unsubscribe(
    endpoint: str | None = Query(default=None),
    telegram_chat_id: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db_session),
) -> None:
    if not endpoint and not telegram_chat_id:
        raise HTTPException(status_code=400, detail="endpoint or telegram_chat_id required")
    stmt = delete(Subscription)
    if endpoint:
        stmt = stmt.where(Subscription.endpoint == endpoint)
    else:
        stmt = stmt.where(Subscription.telegram_chat_id == telegram_chat_id)
    await session.execute(stmt)
    await session.commit()
