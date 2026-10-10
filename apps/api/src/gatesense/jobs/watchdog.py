"""Sensor watchdog (milestone M8).

The gate-status state machine already treats a device with a stale ``last_seen``
as offline; this job exists purely to *log* the transition and to publish a
per-gate ``sensor_offline:{gate_id}`` cache flag the API/UI can read cheaply
without scanning ``sensor_devices`` on every request.

A gate is considered online when at least one of its devices has a heartbeat
newer than ``settings.sensor_stale_s``.
"""

import argparse
import asyncio
import logging
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.base import BaseScheduler
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from gatesense.cache import get_cache
from gatesense.config import get_settings
from gatesense.models import SensorDevice

logger = logging.getLogger(__name__)


async def watchdog_tick(session: AsyncSession) -> list[str]:
    """Refresh per-gate offline flags. Returns the gate_ids currently offline."""
    settings = get_settings()
    cache = get_cache()
    now = datetime.now(UTC)
    threshold = now - timedelta(seconds=settings.sensor_stale_s)

    devices = (await session.execute(select(SensorDevice))).scalars().all()

    # Aggregate to the gate level: a gate is online if ANY of its devices is fresh.
    gate_online: dict[str, bool] = {}
    for d in devices:
        if not d.gate_id:
            continue
        fresh = d.last_seen is not None and d.last_seen >= threshold
        gate_online[d.gate_id] = gate_online.get(d.gate_id, False) or fresh

    offline: list[str] = []
    for gate_id, online in gate_online.items():
        # ttl > tick interval keeps the flag warm; it lapses if the watchdog dies.
        await cache.set(
            f"sensor_offline:{gate_id}", not online, ttl_s=settings.sensor_stale_s * 2
        )
        if not online:
            offline.append(gate_id)
            logger.warning(
                "sensor offline: gate=%s has no heartbeat within %ss",
                gate_id,
                settings.sensor_stale_s,
            )
    return offline


def register(
    scheduler: BaseScheduler, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Register the 60s watchdog on the integrator's scheduler."""

    async def _job() -> None:
        async with session_factory() as session:
            await watchdog_tick(session)

    scheduler.add_job(
        _job,
        "interval",
        seconds=60,
        id="sensor_watchdog",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )


async def _run_once() -> list[str]:
    from gatesense.db import dispose_engine, get_sessionmaker

    try:
        async with get_sessionmaker()() as session:
            return await watchdog_tick(session)
    finally:
        await dispose_engine()


def main() -> None:
    parser = argparse.ArgumentParser(prog="gatesense.jobs.watchdog")
    parser.add_argument("--once", action="store_true", help="run a single tick and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if not args.once:
        parser.error("only --once is supported")
    print(asyncio.run(_run_once()))


if __name__ == "__main__":
    main()
