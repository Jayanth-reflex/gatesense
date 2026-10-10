"""Live-status poller (milestone M3).

Finds the trains scheduled to cross BMO inside the polling window, asks the
configured provider for each one's running status (bounded concurrency), writes
``live_positions`` rows, and caches the latest status per train for the API.
"""

import argparse
import asyncio
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.base import BaseScheduler
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from gatesense.cache import get_cache
from gatesense.config import Settings, get_settings
from gatesense.db import get_sessionmaker
from gatesense.models import LivePosition, Schedule
from gatesense.providers.base import LiveStatus
from gatesense.providers.factory import get_provider
from gatesense.timetable import runs_on

logger = logging.getLogger(__name__)

# date.weekday(): Monday == 0 .. Sunday == 6


def _dates_spanning(start: date, end: date) -> list[date]:
    out: list[date] = []
    d = start
    while d <= end:
        out.append(d)
        d += timedelta(days=1)
    return out


def _live_status_to_cache(ls: LiveStatus) -> dict:
    return {
        "train_number": ls.train_number,
        "observed_at": ls.observed_at.isoformat(),
        "last_station": ls.last_station,
        "delay_min": ls.delay_min,
        "next_station": ls.next_station,
        "eta_next": ls.eta_next.isoformat() if ls.eta_next else None,
        "source": ls.source,
    }


async def _due_train_numbers(
    session: AsyncSession, settings: Settings, now_utc: datetime
) -> list[str]:
    """Distinct trains whose scheduled BMO time falls in [now-1h, now+window]."""
    tz = ZoneInfo(settings.timezone)
    now_ist = now_utc.astimezone(tz)
    window_start = now_ist - timedelta(hours=1)
    window_end = now_ist + timedelta(hours=settings.poll_window_hours)

    rows = (
        await session.execute(
            select(
                Schedule.train_number,
                Schedule.arr,
                Schedule.dep,
                Schedule.days_of_week,
            ).where(Schedule.station_code == settings.station_code)
        )
    ).all()

    # Window is at most ~4h, but can straddle midnight, so check every date it covers.
    candidate_dates = _dates_spanning(window_start.date(), window_end.date())
    due: set[str] = set()
    for train_number, arr, dep, dow in rows:
        crossing = dep or arr  # dep is the wall-clock the train leaves the crossing
        if crossing is None:
            continue
        for day in candidate_dates:
            sched_dt = datetime.combine(day, crossing, tzinfo=tz)
            if (
                window_start <= sched_dt <= window_end
                and runs_on(dow, day)
            ):
                due.add(train_number)
                break
    return sorted(due)


async def poll_once(session: AsyncSession) -> int:
    """Run one poll cycle. Returns the number of live_positions rows written."""
    settings = get_settings()
    provider = get_provider(settings)
    cache = get_cache()
    now_utc = datetime.now(ZoneInfo("UTC"))

    trains = await _due_train_numbers(session, settings, now_utc)
    if not trains:
        return 0

    sem = asyncio.Semaphore(3)  # respect provider rate limits (claude.md §4(a))

    async def _guarded(number: str) -> LiveStatus | None:
        async with sem:
            try:
                return await provider.train_status(number)
            except NotImplementedError:
                raise  # misconfigured provider (e.g. ntes) — fail loudly
            except Exception as exc:  # a single train hiccup must not abort the batch
                logger.warning("provider.train_status failed for %s: %s", number, exc)
                return None

    results = await asyncio.gather(*[_guarded(n) for n in trains])

    written = 0
    for ls in results:
        if ls is None:
            continue
        session.add(
            LivePosition(
                train_number=ls.train_number,
                observed_at=ls.observed_at,
                last_station=ls.last_station,
                delay_min=ls.delay_min,
                next_station=ls.next_station,
                eta_next=ls.eta_next,
                source=ls.source,
            )
        )
        await cache.set(
            f"live:{ls.train_number}",
            _live_status_to_cache(ls),
            ttl_s=settings.poll_interval_s * 2,
        )
        written += 1

    await session.commit()
    logger.info("poll_once: %d/%d trains returned status", written, len(trains))
    return written


def register(scheduler: BaseScheduler, session_factory: async_sessionmaker[AsyncSession]) -> None:
    """Register the recurring poll job on the integrator's scheduler.

    ``session_factory`` is an async_sessionmaker (call it to open a session),
    e.g. ``register(scheduler, get_sessionmaker())``.
    """
    settings = get_settings()

    async def _job() -> None:
        async with session_factory() as session:
            await poll_once(session)

    scheduler.add_job(
        _job,
        "interval",
        seconds=settings.poll_interval_s,
        id="live_poller",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )


async def _run_once() -> int:
    from gatesense.db import dispose_engine

    try:
        async with get_sessionmaker()() as session:
            return await poll_once(session)
    finally:
        await dispose_engine()


def main() -> None:
    parser = argparse.ArgumentParser(prog="gatesense.jobs.poller")
    parser.add_argument("--once", action="store_true", help="run a single poll cycle and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if not args.once:
        parser.error("only --once is supported")
    print(asyncio.run(_run_once()))


if __name__ == "__main__":
    main()
