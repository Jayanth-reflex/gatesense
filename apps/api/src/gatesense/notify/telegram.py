"""Telegram Bot delivery + inbound /start handling.

Free, unlimited broadcast channel. ``handle_updates_once`` long-polls
``getUpdates`` and self-serves subscription: anyone who sends ``/start`` to the
bot gets a telegram Subscription row for the primary gate.

CLI:  uv run python -m gatesense.notify.telegram --poll-once
"""

import argparse
import asyncio
import logging

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.cache import get_cache
from gatesense.config import get_settings
from gatesense.models import Subscription

log = logging.getLogger(__name__)

_API = "https://api.telegram.org/bot{token}/{method}"
_OFFSET_KEY = "tg:offset"
_LONGPOLL_S = 20

_WELCOME = (
    "👋 <b>GateSense</b> alerts are on for Bolarum level crossing "
    "<b>LC-250</b>.\n"
    "You'll get a heads-up a few minutes before the gate closes, plus a ping "
    "when it actually closes and reopens."
)


async def send_telegram(chat_id: str, text: str) -> bool:
    """Send an HTML message to one chat. Returns True on success."""
    settings = get_settings()
    token = settings.telegram_bot_token
    if not token:
        return False
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(
                _API.format(token=token, method="sendMessage"),
                json={
                    "chat_id": chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
            )
        if r.status_code == 200 and r.json().get("ok"):
            return True
        log.warning("telegram sendMessage failed: %s %s", r.status_code, r.text[:200])
        return False
    except Exception as exc:
        log.warning("telegram send error: %s", exc)
        return False


async def broadcast_channel(text: str) -> bool:
    """Broadcast to the configured public channel (settings.telegram_channel)."""
    settings = get_settings()
    if not settings.telegram_channel:
        return False
    return await send_telegram(settings.telegram_channel, text)


async def handle_updates_once(session: AsyncSession) -> int:
    """Poll getUpdates once; subscribe /start senders. Returns new subs created.

    The read offset is persisted in cache key 'tg:offset' so already-seen
    updates are not reprocessed (durable only with a shared cache like Redis).
    """
    settings = get_settings()
    token = settings.telegram_bot_token
    if not token:
        return 0

    cache = get_cache()
    offset = await cache.get(_OFFSET_KEY)
    params: dict[str, int] = {"timeout": _LONGPOLL_S}
    if offset is not None:
        params["offset"] = int(offset)

    try:
        async with httpx.AsyncClient(timeout=_LONGPOLL_S + 15) as client:
            r = await client.get(
                _API.format(token=token, method="getUpdates"), params=params
            )
        data = r.json()
    except Exception as exc:
        log.warning("telegram getUpdates error: %s", exc)
        return 0

    if not data.get("ok"):
        log.warning("telegram getUpdates not ok: %s", str(data)[:200])
        return 0

    created = 0
    max_update_id: int | None = None
    seen_this_batch: set[str] = set()

    for upd in data.get("result", []):
        uid = upd.get("update_id")
        if uid is not None:
            max_update_id = uid if max_update_id is None else max(max_update_id, uid)

        msg = upd.get("message") or upd.get("edited_message")
        if not msg:
            continue
        text = (msg.get("text") or "").strip()
        if not text.startswith("/start"):
            continue
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None:
            continue
        chat_id = str(chat_id)

        already = seen_this_batch and chat_id in seen_this_batch
        if not already:
            existing = (
                await session.execute(
                    select(Subscription.id).where(
                        Subscription.channel == "telegram",
                        Subscription.telegram_chat_id == chat_id,
                    )
                )
            ).first()
            if existing is None:
                session.add(
                    Subscription(
                        channel="telegram",
                        gate_id=settings.primary_gate_id,
                        telegram_chat_id=chat_id,
                    )
                )
                created += 1
            seen_this_batch.add(chat_id)
        await send_telegram(chat_id, _WELCOME)

    if max_update_id is not None:
        await cache.set(_OFFSET_KEY, max_update_id + 1)
    await session.commit()
    return created


def register(scheduler, session_factory) -> None:
    """Poll for /start messages so people can subscribe from the bot. No-op
    without a bot token."""
    if not get_settings().telegram_bot_token:
        return

    async def _job() -> None:
        async with session_factory() as session:
            await handle_updates_once(session)

    scheduler.add_job(
        _job,
        "interval",
        # Each run long-polls for up to _LONGPOLL_S; max_instances=1 keeps runs
        # from overlapping, so this is the idle gap between polls.
        seconds=5,
        id="telegram_updates",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )


async def _run_poll_once() -> None:
    from gatesense.db import dispose_engine, get_sessionmaker

    try:
        async with get_sessionmaker()() as session:
            created = await handle_updates_once(session)
        print(f"poll-once complete; new telegram subscribers: {created}")
    finally:
        await dispose_engine()


def main() -> None:
    parser = argparse.ArgumentParser(description="GateSense Telegram bot")
    parser.add_argument(
        "--poll-once", action="store_true", help="poll getUpdates once and exit"
    )
    args = parser.parse_args()
    if args.poll_once:
        asyncio.run(_run_poll_once())
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
