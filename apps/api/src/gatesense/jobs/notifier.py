"""Upcoming-closure notifier (milestone M7).

Every ``notifier_interval_s`` it rebuilds the predicted closures for the primary
gate and alerts subscribers about any whose close time falls inside the lead
window ``[now, now + notify_lead_s]``. Dedup lives in the dispatcher, so firing
this tick repeatedly is safe.
"""

import argparse
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.base import BaseScheduler
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from gatesense.config import get_settings
from gatesense.notify.dispatcher import notify_upcoming_closure

logger = logging.getLogger(__name__)


async def notifier_tick(session: AsyncSession) -> int:
    """Run one notifier pass. Returns the number of messages delivered.

    ``build_upcoming_closures`` is imported lazily so this module stays importable
    even while the prediction engine is being written in parallel.
    """
    from gatesense.prediction.engine import build_upcoming_closures

    settings = get_settings()
    now = datetime.now(timezone.utc)
    lead_end = now + timedelta(seconds=settings.notify_lead_s)

    windows = await build_upcoming_closures(session, settings.primary_gate_id, now)

    sent = 0
    for window in windows:
        close = window.predicted_close
        if close.tzinfo is None:
            close = close.replace(tzinfo=timezone.utc)
        if now <= close <= lead_end:
            sent += await notify_upcoming_closure(session, window)
    if sent:
        logger.info("notifier_tick: delivered %d message(s)", sent)
    return sent


def register(scheduler: BaseScheduler, session_factory: async_sessionmaker[AsyncSession]) -> None:
    """Register the recurring notifier job on the integrator's scheduler.

    ``session_factory`` is an async_sessionmaker, e.g. ``get_sessionmaker()``.
    """
    settings = get_settings()

    async def _job() -> None:
        async with session_factory() as session:
            await notifier_tick(session)

    scheduler.add_job(
        _job,
        "interval",
        seconds=settings.notifier_interval_s,
        id="notifier",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )


async def _run_once() -> int:
    from gatesense.db import dispose_engine, get_sessionmaker

    try:
        async with get_sessionmaker()() as session:
            return await notifier_tick(session)
    finally:
        await dispose_engine()


def main() -> None:
    parser = argparse.ArgumentParser(prog="gatesense.jobs.notifier")
    parser.add_argument("--once", action="store_true", help="run a single notifier tick and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if not args.once:
        parser.error("only --once is supported")
    try:
        print(asyncio.run(_run_once()))
    except ImportError as exc:
        # The prediction engine may not exist yet in parallel development.
        print(f"notifier: prediction engine unavailable ({exc}); nothing to do")


if __name__ == "__main__":
    main()
