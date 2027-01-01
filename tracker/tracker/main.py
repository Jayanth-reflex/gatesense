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
import psycopg
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import alerts, gate, record
from .feed import IST, RailRadar
from .store import Store, connect

log = logging.getLogger(__name__)
STATION = os.environ.get("STATION", "BMO")
DATA = Path(os.environ.get("DATA_DIR", "data"))
HOSTED = "VERCEL" in os.environ  # no disk, and nothing runs between requests
FEED_INTERVAL_S = int(os.environ.get("FEED_INTERVAL_S", "600" if HOSTED else "300"))
KEYS = [os.environ[k] for k in ("RAILRADAR_KEY", "RAILRADAR_KEY_2") if os.environ.get(k)]
FEED_MONTHLY_LIMIT = int(os.environ.get("FEED_MONTHLY_LIMIT", "500")) * max(1, len(KEYS))
CONTACT = os.environ.get("PUSH_CONTACT", "mailto:admin@example.com")
REPORT_EVERY_S = 60
TIMETABLE_DAYS = 7
HISTORY_DAYS = 90  # the average hardly moves, and each train costs a request
HISTORY_RESERVE = 30  # past data uses only requests the live board can spare
FAST_INTERVAL_S = 300  # when more than FAST_RESERVE requests are left
FAST_RESERVE = 50
SEED = Path(__file__).parent / "seed.json"  # boards of 2026-12-26 and 27, and past averages
SEED_VERSION = "2"  # 2 added how the delay builds up along each route
AHEAD_S = 8 * 3600
CHANCE_MIN = 60
RECORD_FROM_S, RECORD_TO_S = 27 * 86400, 26 * 3600  # RailRadar keeps 30 days. By 26 hours a run is over
RECORD_RESERVE = 20  # requests kept for visitors. What they do not use goes to the recording
RECORD_MAX = 25 * len(KEYS)  # RailRadar allows each key 30 a minute


def now_s() -> int:
    return int(time.time())


def started(report: dict) -> str:
    """The day the train of a report left its first station."""
    return str(datetime.fromtimestamp(report["sched"], IST).date() - timedelta(days=report["day"] - 1))


class App:
    def __init__(self, url: str, feed: RailRadar | None):
        self.url, self.feed = url, feed
        self.lock = asyncio.Lock()

    async def refresh(self) -> None:
        """Fetch trains if due. Called only when someone is looking or has alerts on, to save requests."""
        if not self.feed:
            return
        async with self.lock:
            now = now_s()
            with connect(self.url) as store:
                left = self._requests_left(store, now)
                gap = min(FEED_INTERVAL_S, FAST_INTERVAL_S) if left > FAST_RESERVE else FEED_INTERVAL_S
                if now - int(store.get("tried_at")) < gap:
                    return
                old = now - int(store.get("timetable_at")) > TIMETABLE_DAYS * 86400 or not store.all_trains()
                report = store.report_due(now)
                train = None if report else store.history_due(now - HISTORY_DAYS * 86400)
                run = store.past_run(report["number"], started(report)) if report else None
            timetable = board = past = None
            used = 0
            try:
                if old and used < left:
                    used += 1
                    timetable = await self.feed.timetable(STATION)
                if used < left:
                    used += 1
                    board = await self.feed.board(STATION)
                if train and left - used > HISTORY_RESERVE:
                    used += 1
                    past = await self.feed.history(train, STATION)
                if report and not run and left - used > HISTORY_RESERVE:
                    used += 1
                    run = {"number": report["number"], "started": started(report), "sched": report["sched"]}
                    run |= await self.feed.past_run(run["number"], run["started"], STATION)
            except (httpx.HTTPError, KeyError, ValueError) as e:
                log.warning("train feed failed: %r", e)
            if not used:
                return
            with connect(self.url) as store, store.locked():
                self._seed(store)
                store.set("tried_at", now)
                key = self._month(now)
                store.set(key, int(store.get(key)) + used)
                if timetable is not None:
                    store.save_timetable(timetable)
                    store.set("timetable_at", now)
                if board is not None:
                    store.save_board(board, now)
                    store.set("board_at", now)
                if past is not None:
                    store.save_history(train["number"], past, now)
                if run and "stops" in run:
                    store.save_past_run(run)
                    store.check_report(report["id"], (run["arr"], run["dep"]) if run["arr"] and run["dep"] else None)

    def _seed(self, store: Store) -> None:
        """Start with the past data collected before the tracker kept its own."""
        done = store.get("seeded")
        if STATION != "BMO" or done == SEED_VERSION or not SEED.exists():
            return
        seed = json.loads(SEED.read_text())
        for number, h in seed["history"].items():
            store.save_history(number, h, seed["history_at"])
        if done == "0":
            for b in seed["boards"]:
                store.save_board(b["rows"], b["at"])
        store.set("seeded", SEED_VERSION)

    async def record(self) -> None:
        """Save real past runs and the weather. Once a day, whoever asks."""
        if not self.feed:
            return
        now = now_s()
        today = str(datetime.fromtimestamp(now, IST).date())
        with connect(self.url) as store:
            with store.locked():
                if store.get("recorded_on") == today:
                    return
                store.set("recorded_on", today)
                left = self._requests_left(store, now)
                n = min(RECORD_MAX, left - RECORD_RESERVE)
                runs = store.runs_between(now - RECORD_FROM_S, now - RECORD_TO_S)
                due = record.choose(runs, store.past_runs(now - RECORD_FROM_S), n)
                store.set(self._month(now), int(store.get(self._month(now))) + len(due))
            try:
                for run in due:
                    store.save_past_run(run | await self.feed.past_run(run["number"], run["started"], STATION))
            except (httpx.HTTPError, KeyError, ValueError) as e:
                log.warning("recording stopped: %r", e)
            since = store.first_day_without_weather()
            yesterday = str(datetime.fromtimestamp(now, IST).date() - timedelta(days=1))
            if not since or since > yesterday:
                return
            try:
                if days := await record.weather(self.feed.client, since, yesterday):
                    store.save_days(days)
            except (httpx.HTTPError, KeyError, ValueError) as e:
                log.warning("weather failed: %r", e)

    def _month(self, now: int) -> str:
        return "requests:" + datetime.fromtimestamp(now, IST).strftime("%Y-%m")

    def _requests_left(self, store: Store, now: int) -> int:
        """Requests are released day by day, so one busy day cannot use up the month."""
        t = datetime.fromtimestamp(now, IST)
        released = math.ceil(FEED_MONTHLY_LIMIT * t.day / calendar.monthrange(t.year, t.month)[1])
        return released - int(store.get(self._month(now)))

    def closures(self, store: Store, now: int) -> list[gate.Closure]:
        return gate.forecast(self.trains(store, now), *store.timings())

    def trains(self, store: Store, now: int) -> list[gate.Train]:
        return store.trains(now - 3600, now + AHEAD_S, now)

    async def alert_loop(self, key) -> None:
        while True:
            try:
                now = now_s()
                with connect(self.url) as store:
                    subs = store.subscriptions()
                if any(s["waiting_since"] or alerts.in_hours(s, now) for s in subs):
                    await self.refresh()
                    with connect(self.url) as store:
                        await alerts.send_due(store, key, CONTACT, now, self.closures(store, now))
            except Exception:
                log.exception("alert round failed")  # one bad round must not stop all later alerts
            await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not KEYS:
        log.warning("RAILRADAR_KEY is not set: no train data, reports only")
    feed = RailRadar(KEYS) if KEYS else None
    core = app.state.core = App(os.environ["POSTGRES_URL"], feed)
    with connect(core.url) as store:
        store.create_tables()
    if HOSTED:
        app.state.push_key = None  # alerts need a server that keeps running
        yield
        return
    DATA.mkdir(parents=True, exist_ok=True)
    key = alerts.load_key(DATA / "push_key.pem")
    app.state.push_key = alerts.public_key(key)
    task = asyncio.create_task(core.alert_loop(key))
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(psycopg.OperationalError)
def database_down(request: Request, e: psycopg.OperationalError):
    log.warning("database failed: %s", e)
    return Response(status_code=503)


@app.get("/api/state")
async def state(response: Response):
    core: App = app.state.core
    await core.refresh()
    now = now_s()
    with connect(core.url) as store:
        around, timings = core.trains(store, now), store.timings()
        closures = gate.forecast(around, *timings)
        ok = store.feed_ok(now)
        updated = int(store.get("board_at"))
        reports = store.reports_since(now - gate.REPORT_TTL_S)
        trains = [t for t in around if t.dep >= now]
    # Vercel answers most visitors from this copy. The page adds its age to "now".
    # Browsers get no copy: they would show an old forecast when the signal drops.
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vercel-CDN-Cache-Control"] = "max-age=15, stale-while-revalidate=30"
    return {
        "now": now,
        "feed": {"ok": ok, "updated": updated},
        "status": gate.status(now, reports, closures, ok),
        "closures": [{
            "shut": c.shut, "open": c.open, "live": c.live,
            "trains": [f"{t.number} {t.name}" for t in c.trains],
        } for c in closures if c.open > now],
        # For each of the next minutes, how likely the gate is shut.
        "chance": [round(gate.chance_shut(now + m * 60, now, around, *timings), 2) for m in range(CHANCE_MIN + 1)],
        "trains": [{
            "number": t.number, "name": t.name, "sched": t.sched, "dep": t.dep, "live": t.live,
            "delay": t.delay_min, "usual": t.usual_delay_min,
        } for t in trains],
        "push_key": app.state.push_key,
    }


@app.get("/api/insights")
def insights(response: Response):
    """The usual week, every train, and how past forecasts did."""
    now = now_s()
    today = datetime.fromtimestamp(now, IST).replace(hour=0, minute=0, second=0, microsecond=0)
    with connect(app.state.core.url) as store:
        if store.has_timetable():
            response.headers["Cache-Control"] = "max-age=60"
            response.headers["Vercel-CDN-Cache-Control"] = "max-age=600, stale-while-revalidate=3600"
        timings = store.timings()
        week = []
        for day in range(7):
            start = int((today + timedelta(days=(day - today.weekday()) % 7)).timestamp())
            trains = store.timetable_trains(start - 3600, start + 90000)
            week.append(gate.usual_day(gate.forecast(trains, *timings), start))
        return {
            "week": week, "unscheduled": store.unscheduled_by_hour(now), "trains": store.all_trains(),
            "past_days": store.past_days(now), "errors": store.forecast_errors(), "accuracy": store.accuracy(now),
            "patterns": store.patterns(),
        }


@app.get("/api/record", status_code=204)
async def record_day():
    """Called daily by Vercel (vercel.json)."""
    await app.state.core.record()


class ReportIn(BaseModel):
    kind: Literal["shut", "open", "just_shut", "just_opened"]


@app.post("/api/report", status_code=204)
def report(body: ReportIn, request: Request, response: Response):
    core: App = app.state.core
    now = now_s()
    device = request.cookies.get("device") or secrets.token_hex(16)
    # Vercel sets x-real-ip itself. Anywhere else a visitor could forge it.
    address = request.headers.get("x-real-ip", "") if HOSTED else request.client.host
    with connect(core.url) as store, store.locked():
        if store.get("salt", "") == "":
            store.set("salt", secrets.token_hex(16))
        # Addresses are kept only as a salted hash, to count different people.
        ip = hashlib.sha256((store.get("salt") + address).encode()).hexdigest()[:16]
        if any(r.device == device or r.ip == ip for r in store.reports_since(now - REPORT_EVERY_S + 1)):
            raise HTTPException(429)
        judged = gate.judge(now, body.kind, core.closures(store, now))
        if not store.feed_ok(now):  # without train data nothing can be called unscheduled or scored
            judged = dict.fromkeys(judged)
        store.add_report(gate.Report(now, body.kind, device, ip), judged)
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
def subscribe(s: SubscriptionIn):
    if not app.state.push_key:
        raise HTTPException(404)
    if not alerts.allowed_endpoint(s.endpoint):
        raise HTTPException(422)
    with connect(app.state.core.url) as store:
        store.subscribe({
            "endpoint": s.endpoint, "p256dh": s.keys.p256dh, "auth": s.keys.auth, "lang": s.lang,
            "days": s.days, "from_min": s.from_min, "to_min": s.to_min,
            "waiting_since": now_s() if s.wait else None})


class EndpointIn(BaseModel):
    endpoint: str


@app.post("/api/unsubscribe", status_code=204)
def unsubscribe(s: EndpointIn):
    with connect(app.state.core.url) as store:
        store.unsubscribe(s.endpoint)


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
