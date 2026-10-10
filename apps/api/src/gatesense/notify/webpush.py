"""Web Push (VAPID) delivery.

``pywebpush.webpush`` is synchronous and does blocking network I/O, so we run it
in a worker thread. A 404/410 from the push service means the subscription is
gone for good (unsubscribed / expired) — we delete the row so it is never tried
again.
"""

import asyncio
import json
import logging

from pywebpush import WebPushException, webpush
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.config import get_settings
from gatesense.models import Subscription

log = logging.getLogger(__name__)

_warned_no_vapid = False


def _send_sync(subscription_info: dict, payload: str, private_key: str, subject: str) -> None:
    # vapid_claims is mutated in place by pywebpush (it adds `exp`/`aud`);
    # build a fresh dict per call so concurrent sends never share state.
    webpush(
        subscription_info=subscription_info,
        data=payload,
        vapid_private_key=private_key,
        vapid_claims={"sub": subject},
    )


async def send_webpush(
    sub: Subscription,
    title: str,
    body: str,
    url: str = "/",
    session: AsyncSession | None = None,
) -> bool:
    """Send one web-push message. Returns True on delivery.

    On a 404/410 (subscription gone) the row is deleted when ``session`` is
    given. Missing VAPID config logs once and returns False rather than raising.
    """
    global _warned_no_vapid
    settings = get_settings()
    if not settings.vapid_private_key:
        if not _warned_no_vapid:
            log.warning(
                "VAPID keys unset — web push disabled. "
                "Run: uv run python -m gatesense.scripts.gen_vapid"
            )
            _warned_no_vapid = True
        return False

    if not (sub.endpoint and sub.p256dh and sub.auth):
        return False

    subscription_info = {
        "endpoint": sub.endpoint,
        "keys": {"p256dh": sub.p256dh, "auth": sub.auth},
    }
    payload = json.dumps({"title": title, "body": body, "url": url})

    try:
        await asyncio.to_thread(
            _send_sync,
            subscription_info,
            payload,
            settings.vapid_private_key,
            settings.vapid_subject,
        )
        return True
    except WebPushException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (404, 410):
            if session is not None:
                await session.execute(delete(Subscription).where(Subscription.id == sub.id))
                await session.commit()
            return False
        log.warning("web push failed (status=%s): %s", status, exc)
        return False
    except Exception as exc:  # transport/DNS/etc. — never crash the dispatcher
        log.warning("web push error: %s", exc)
        return False
