import asyncio
import logging
from contextlib import asynccontextmanager

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from gatesense.api.routers import api_router
from gatesense.config import get_settings
from gatesense.db import dispose_engine, get_sessionmaker
from gatesense.jobs import notifier, pattern_mining, poller, watchdog
from gatesense.notify import telegram
from gatesense.prediction import engine as prediction_engine

log = logging.getLogger("gatesense")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    session_factory = get_sessionmaker()
    scheduler: AsyncIOScheduler | None = None
    mqtt = None

    if settings.scheduler_enabled:
        scheduler = AsyncIOScheduler(timezone=settings.timezone)
        poller.register(scheduler, session_factory)
        notifier.register(scheduler, session_factory)
        watchdog.register(scheduler, session_factory)
        pattern_mining.register(scheduler, session_factory)
        prediction_engine.register(scheduler, session_factory)
        telegram.register(scheduler, session_factory)
        scheduler.start()
        log.info("scheduler started: %s", ", ".join(j.id for j in scheduler.get_jobs()))

    if settings.mqtt_enabled:
        try:
            from gatesense.mqtt.subscriber import create

            mqtt = create(session_factory)
            mqtt.start(asyncio.get_running_loop())
            log.info("mqtt subscriber started")
        except Exception as exc:  # broker down must never block API startup
            log.warning("mqtt subscriber failed to start: %s", exc)
            mqtt = None

    try:
        yield
    finally:
        if mqtt is not None:
            await mqtt.stop()
        if scheduler is not None:
            scheduler.shutdown(wait=False)
        await dispose_engine()


app = FastAPI(title="GateSense API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.get("/readyz")
async def readyz():
    settings = get_settings()
    async with get_sessionmaker()() as session:
        await session.execute(text("SELECT 1"))
    return {"ok": True, "provider": settings.live_status_provider}
