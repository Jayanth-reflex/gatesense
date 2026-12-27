"""Web server. Run with: uvicorn tracker.main:app"""

import asyncio
import calendar
import hashlib
import json
import logging
import math
import os
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import alerts, blob, gate
from .feed import IST, RailRadar
from .store import Store

log = logging.getLogger(__name__)
STATION = os.environ.get("STATION", "BMO")
DATA = Path(os.environ.get("DATA_DIR", "data"))
HOSTED = "VERCEL" in os.environ  # no disk, and nothing runs between requests
FEED_INTERVAL_S = int(os.environ.get("FEED_INTERVAL_S", "600" if HOSTED else "300"))
FEED_MONTHLY_LIMIT = int(os.environ.get("FEED_MONTHLY_LIMIT", "500"))
CONTACT = os.environ.get("PUSH_CONTACT", "mailto:admin@example.com")
REPORT_EVERY_S = 60
TIMETABLE_DAYS = 7
HISTORY_DAYS = 30
HISTORY_RESERVE = 30  # past averages use only requests the live board can spare
SEED = Path(__file__).parent / "seed.json"  # boards of 2026-12-26 and 27, and past averages
AHEAD_S = 8 * 3600


def now_s() -> int:
    return int(time.time())


class App:
    def __init__(self, store: Store, feed: RailRadar | None, saved: blob.Blob | None = None):
        self.store, self.feed, self.saved = store, feed, saved
        self.lock, self.write_lock = asyncio.Lock(), asyncio.Lock()

    async def write(self, change) -> None:
        """Apply change() to the database and save it. It runs again if another server saved first."""
        if not self.saved:
            return change()
        async with self.write_lock:
            for _ in range(3):
                change()
                if await self.saved.push(self.store):
                    return
                await self.saved.pull(self.store)
            raise blob.BlobError("could not save, other servers keep saving first")

    async def reload(self) -> None:
        if self.saved:
            async with self.write_lock:
                await self.saved.pull(self.store, blob.RELOAD_S)

    async def refresh(self) -> None:
        """Fetch trains if due. Called only when someone is looking or has alerts on, to save requests."""
        if not self.feed:
            return
        async with self.lock:
            now = now_s()
            if now - int(self.store.get("tried_at")) < FEED_INTERVAL_S:
                return
            left = self._requests_left(now)
            timetable = board = past = None
            used = 0
            try:
                old = now - int(self.store.get("timetable_at")) > TIMETABLE_DAYS * 86400
                if (old or not self.store.all_trains()) and used < left:
                    used += 1
                    timetable = await self.feed.timetable(STATION)
                if used < left:
                    used += 1
                    board = await self.feed.board(STATION)
                train = self.store.history_due(now - HISTORY_DAYS * 86400)
                if train and left - used > HISTORY_RESERVE:
                    used += 1
                    past = await self.feed.history(train, STATION)
            except (httpx.HTTPError, KeyError, ValueError) as e:
                log.warning("train feed failed: %r", e)

            def save():
                self._seed()
                self.store.set("tried_at", now)
                key = self._month(now)
                self.store.set(key, int(self.store.get(key)) + used)
                if timetable is not None:
                    self.store.save_timetable(timetable)
                    self.store.set("timetable_at", now)
                if board is not None:
                    self.store.save_board(board, now)
                    self.store.set("board_at", now)
                if past is not None:
                    self.store.save_history(train["number"], past, now)

            if used:
                await self.write(save)

    def _seed(self) -> None:
        """Start with the past data collected before the tracker kept its own."""
        if STATION != "BMO" or self.store.get("seeded") != "0" or not SEED.exists():
            return
        seed = json.loads(SEED.read_text())
        for number, h in seed["history"].items():
            self.store.save_history(number, h, seed["history_at"])
        for b in seed["boards"]:
            self.store.save_board(b["rows"], b["at"])
        self.store.set("seeded", 1)

    def _month(self, now: int) -> str:
        return "requests:" + datetime.fromtimestamp(now, IST).strftime("%Y-%m")

    def _requests_left(self, now: int) -> int:
        """Requests are released day by day, so one busy day cannot use up the month."""
        t = datetime.fromtimestamp(now, IST)
        released = math.ceil(FEED_MONTHLY_LIMIT * t.day / calendar.monthrange(t.year, t.month)[1])
        return released - int(self.store.get(self._month(now)))

    def closures(self, now: int) -> list[gate.Closure]:
        return gate.forecast(self.store.trains(now - 3600, now + AHEAD_S, now), *self.store.timings())

    async def alert_loop(self, key) -> None:
        while True:
            try:
                now = now_s()
                subs = self.store.subscriptions()
                if any(s["waiting_since"] or alerts.in_hours(s, now) for s in subs):
                    await self.refresh()
                    await alerts.send_due(self.store, key, CONTACT, now, self.closures(now))
            except Exception:
                log.exception("alert round failed")  # one bad round must not stop all later alerts
            await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(app: FastAPI):
    api_key = os.environ.get("RAILRADAR_KEY")
    if not api_key:
        log.warning("RAILRADAR_KEY is not set: no train data, reports only")
    feed = RailRadar(api_key) if api_key else None
    if HOSTED:
        app.state.push_key = None  # alerts need a server that keeps running
        app.state.core = App(Store(":memory:"), feed, blob.from_env())
        yield
        return
    DATA.mkdir(parents=True, exist_ok=True)
    key = alerts.load_key(DATA / "push_key.pem")
    app.state.push_key = alerts.public_key(key)
    app.state.core = App(Store(str(DATA / "tracker.db")), feed)
    task = asyncio.create_task(app.state.core.alert_loop(key))
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/api/state")
async def state(response: Response):
    core: App = app.state.core
    try:
        await core.reload()
        await core.refresh()
    except blob.BlobError as e:
        log.warning("storage failed: %s", e)
    now, store = now_s(), core.store
    closures = core.closures(now)
    ok = store.feed_ok(now)
    # Vercel answers most visitors from this copy. The page adds its age to "now".
    # Browsers get no copy: they would show an old forecast when the signal drops.
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vercel-CDN-Cache-Control"] = "max-age=15, stale-while-revalidate=30"
    return {
        "now": now,
        "feed": {"ok": ok, "updated": int(store.get("board_at"))},
        "status": gate.status(now, store.reports_since(now - gate.REPORT_TTL_S), closures, ok),
        "closures": [{
            "shut": c.shut, "open": c.open, "spread": c.spread, "live": c.live,
            "trains": [t.name for t in c.trains],
        } for c in closures if c.open > now],
        "trains": [{
            "number": t.number, "name": t.name, "sched": t.sched, "dep": t.dep, "live": t.live,
            "delay": t.delay_min, "usual": t.usual_delay_min,
        } for t in store.trains(now, now + AHEAD_S, now)],
        "push_key": app.state.push_key,
    }


@app.get("/api/insights")
async def insights(response: Response):
    """The usual week, every train, and how past forecasts did."""
    core: App = app.state.core
    try:
        await core.reload()
    except blob.BlobError as e:
        log.warning("storage failed: %s", e)
    store, now = core.store, now_s()
    if store.has_timetable():
        response.headers["Cache-Control"] = "max-age=60"
        response.headers["Vercel-CDN-Cache-Control"] = "max-age=600, stale-while-revalidate=3600"
    today = datetime.fromtimestamp(now, IST).replace(hour=0, minute=0, second=0, microsecond=0)
    week = []
    for day in range(7):
        start = int((today + timedelta(days=(day - today.weekday()) % 7)).timestamp())
        trains = store.timetable_trains(start - 3600, start + 90000)
        week.append(gate.usual_day(gate.forecast(trains, *store.timings()), start))
    return {
        "week": week, "unscheduled": store.unscheduled_by_hour(now), "trains": store.all_trains(),
        "past_days": store.past_days(now), "errors": store.forecast_errors(), "accuracy": store.accuracy(now),
    }


class ReportIn(BaseModel):
    kind: Literal["shut", "open", "just_shut", "just_opened"]


@app.post("/api/report", status_code=204)
async def report(body: ReportIn, request: Request, response: Response):
    core: App = app.state.core
    now, store = now_s(), core.store
    device = request.cookies.get("device") or secrets.token_hex(16)
    # Vercel sets x-real-ip itself. Anywhere else a visitor could forge it.
    address = request.headers.get("x-real-ip", "") if HOSTED else request.client.host

    def save():
        if store.get("salt", "") == "":
            store.set("salt", secrets.token_hex(16))
        # Addresses are kept only as a salted hash, to count different people.
        ip = hashlib.sha256((store.get("salt") + address).encode()).hexdigest()[:16]
        if any(r.device == device or r.ip == ip for r in store.reports_since(now - REPORT_EVERY_S + 1)):
            raise HTTPException(429)
        judged = gate.judge(now, body.kind, core.closures(now))
        if not store.feed_ok(now):  # without train data nothing can be called unscheduled or scored
            judged = dict.fromkeys(judged)
        store.add_report(gate.Report(now, body.kind, device, ip), judged)

    try:
        await core.reload()
        await core.write(save)
    except blob.BlobError as e:
        log.warning("report not saved: %s", e)
        raise HTTPException(503) from e
    response.set_cookie("device", device, max_age=31536000, httponly=True, samesite="lax")


class Keys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class SubscriptionIn(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: Keys
    lang: Literal["en", "te", "hi"]
    days: str = Field(pattern=r"^[0-6]{0,7}$")
    from_min: int = Field(ge=0, le=1440)
    to_min: int = Field(ge=0, le=1440)
    wait: bool = False


@app.post("/api/subscribe", status_code=204)
async def subscribe(s: SubscriptionIn):
    if not app.state.push_key:
        raise HTTPException(404)
    if not alerts.allowed_endpoint(s.endpoint):
        raise HTTPException(422)
    app.state.core.store.subscribe({
        "endpoint": s.endpoint, "p256dh": s.keys.p256dh, "auth": s.keys.auth, "lang": s.lang,
        "days": s.days, "from_min": s.from_min, "to_min": s.to_min,
        "waiting_since": now_s() if s.wait else None})


class EndpointIn(BaseModel):
    endpoint: str


@app.post("/api/unsubscribe", status_code=204)
async def unsubscribe(s: EndpointIn):
    app.state.core.store.unsubscribe(s.endpoint)


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
