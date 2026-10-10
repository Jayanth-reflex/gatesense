"""Notification fan-out + dedup (milestone M7).

One place that decides *who* gets a message and guarantees each recipient sees a
given event at most once. Dedup is a claim-then-send ledger in
``sent_notifications`` (unique on ``(closure_key, subscription_id)``): the claim
is inserted with ``ON CONFLICT DO NOTHING ... RETURNING`` and the message is
sent only when the insert took a row, so re-running the notifier tick never
double-alerts. A claim whose send fails is released again, so a transient push
or Telegram error is retried on the next tick instead of losing the alert.

Quiet hours suppress *predicted* closures only; a live "gate just closed/opened"
event is an immediate fan-out (still deduped) because it is time-critical.
"""

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.config import get_settings
from gatesense.models import SentNotification, Subscription
from gatesense.notify.telegram import broadcast_channel, send_telegram
from gatesense.notify.webpush import send_webpush
from gatesense.schemas import ClosureWindowOut

log = logging.getLogger(__name__)

# Ledger id standing in for the public Telegram channel, which has no
# subscriptions row. Real ids come from a BIGSERIAL and start at 1.
_CHANNEL_SUBSCRIPTION_ID = 0


def _ensure_aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _bucket_5min_iso(ts: datetime) -> str:
    """UTC timestamp floored to a 5-minute bucket, as a stable isoformat string."""
    dt = _ensure_aware(ts).astimezone(timezone.utc)
    dt = dt.replace(minute=(dt.minute // 5) * 5, second=0, microsecond=0)
    return dt.isoformat()


def closure_keys(window: ClosureWindowOut, tz: ZoneInfo) -> list[str]:
    """Dedup keys for a predicted closure, earliest train first.

    A predicted close time moves every time a fresh delay arrives, so it cannot
    identify a closure: the same closure would get a new key as it drifted, and
    two different closures could share one. The trains causing it are stable, so
    there is one key per (gate, local date, train). The first key decides whether
    to alert; the rest are claimed alongside it so that a train merged into an
    already-announced closure is not announced again on its own later.
    """
    if not window.train_numbers:
        return [f"{window.gate_id}:{_bucket_5min_iso(window.predicted_close)}"]
    day = _ensure_aware(window.predicted_close).astimezone(tz).date().isoformat()
    return [f"{window.gate_id}:{day}:{train}" for train in window.train_numbers]


def in_quiet_hours(sub: Subscription, now_local_hour: int) -> bool:
    """True if the local hour falls inside the subscription's quiet hours.

    ``quiet_hours`` is an INT4RANGE ``[start, end)`` in local hours. Postgres
    ranges cannot wrap, so an overnight window is stored with its end pushed past
    midnight — 22:00–06:00 is ``[22, 30)`` — and matched against both ``hour``
    and ``hour + 24``.
    """
    qr = sub.quiet_hours
    if qr is None or qr.lower is None or qr.upper is None or qr.lower >= qr.upper:
        return False
    return any(qr.lower <= h < qr.upper for h in (now_local_hour, now_local_hour + 24))


def _hhmm_ist(dt: datetime, ist: ZoneInfo) -> str:
    return _ensure_aware(dt).astimezone(ist).strftime("%H:%M")


async def _claim(session: AsyncSession, keys: list[str], subscription_id: int) -> set[str]:
    """Insert ledger rows for ``keys``; return the ones this call newly claimed."""
    rows = await session.execute(
        pg_insert(SentNotification)
        .values([{"closure_key": k, "subscription_id": subscription_id} for k in keys])
        .on_conflict_do_nothing(index_elements=["closure_key", "subscription_id"])
        .returning(SentNotification.closure_key)
    )
    return set(rows.scalars().all())


async def _release(session: AsyncSession, keys: set[str], subscription_id: int) -> None:
    await session.execute(
        delete(SentNotification).where(
            SentNotification.subscription_id == subscription_id,
            SentNotification.closure_key.in_(keys),
        )
    )


async def _send(session: AsyncSession, sub: Subscription, title: str, body: str) -> bool:
    if sub.channel == "webpush":
        return await send_webpush(sub, title, body, session=session)
    if sub.channel == "telegram" and sub.telegram_chat_id:
        return await send_telegram(sub.telegram_chat_id, body)
    return False


async def _fanout(
    session: AsyncSession,
    gate_id: str,
    keys: list[str],
    title: str,
    body: str,
    respect_quiet: bool,
) -> int:
    """Deliver one message to every subscriber of ``gate_id`` (a subscription with
    ``gate_id IS NULL`` follows every gate) and to the Telegram channel, at most
    once per recipient per ``keys[0]``. Returns the number delivered."""
    settings = get_settings()
    now_local_hour = datetime.now(ZoneInfo(settings.timezone)).hour

    subs = (
        (
            await session.execute(
                select(Subscription).where(
                    or_(Subscription.gate_id == gate_id, Subscription.gate_id.is_(None))
                )
            )
        )
        .scalars()
        .all()
    )
    # (ledger id, sender) pairs; ids are read up front because a failed web push
    # can delete the subscription row out from under us.
    recipients = [
        (sub.id, sub)
        for sub in subs
        if not (respect_quiet and in_quiet_hours(sub, now_local_hour))
    ]
    if settings.telegram_bot_token and settings.telegram_channel:
        recipients.append((_CHANNEL_SUBSCRIPTION_ID, None))

    sent = 0
    for ledger_id, sub in recipients:
        claimed = await _claim(session, keys, ledger_id)
        if keys[0] in claimed:
            delivered = (
                await broadcast_channel(body)
                if sub is None
                else await _send(session, sub, title, body)
            )
            if delivered:
                sent += 1
            else:
                await _release(session, claimed, ledger_id)
        # Commit per recipient: a crash mid-loop must not roll back the claims of
        # messages that already went out, or they would be sent twice.
        await session.commit()
    return sent


async def notify_upcoming_closure(session: AsyncSession, window: ClosureWindowOut) -> int:
    """Alert subscribers a few minutes ahead of a predicted closure."""
    settings = get_settings()
    ist = ZoneInfo(settings.timezone)
    mins = max(1, round(window.duration_s / 60))
    trains = ", ".join(window.train_numbers)
    body = (
        f"🚧 Bolarum gate ({window.gate_id}) likely closing "
        f"~{_hhmm_ist(window.predicted_close, ist)} IST for ~{mins} min"
        f"{f' (train {trains})' if trains else ''}. "
        f"Expected open ~{_hhmm_ist(window.predicted_open, ist)}."
    )
    return await _fanout(
        session,
        window.gate_id,
        closure_keys(window, ist),
        "🚧 Gate closing soon",
        body,
        respect_quiet=True,
    )


async def notify_gate_closed(
    session: AsyncSession, gate_id: str, ts: datetime, detail: str = ""
) -> int:
    """Immediate fan-out when the gate is confirmed closed (sensor/crowd).

    Keyed on a 5-minute bucket of the event time on purpose: a sensor and the
    crowd confirming the same closure, or a flapping boom, alert once.
    """
    ist = ZoneInfo(get_settings().timezone)
    body = f"🚧 Gate just closed at Bolarum ({gate_id}) — {_hhmm_ist(ts, ist)} IST"
    if detail:
        body += f" ({detail})"
    return await _fanout(
        session,
        gate_id,
        [f"{gate_id}:down:{_bucket_5min_iso(ts)}"],
        "🚧 Gate closed",
        body,
        respect_quiet=False,
    )


async def notify_gate_open(session: AsyncSession, gate_id: str, ts: datetime) -> int:
    """Immediate fan-out when the gate reopens."""
    ist = ZoneInfo(get_settings().timezone)
    body = f"✅ Gate open again at Bolarum ({gate_id}) — {_hhmm_ist(ts, ist)} IST"
    return await _fanout(
        session,
        gate_id,
        [f"{gate_id}:up:{_bucket_5min_iso(ts)}"],
        "✅ Gate open",
        body,
        respect_quiet=False,
    )
