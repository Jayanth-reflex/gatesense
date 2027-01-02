"""Web server. Run with: uvicorn tracker.main:app"""

import asyncio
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
from fastapi.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import alerts, gate, record
from .feed import IST, RailRadar
from .store import FRESH_S, Store, connect

log = logging.getLogger(__name__)
STATION = os.environ.get("STATION", "BMO")
DATA = Path(os.environ.get("DATA_DIR", "data"))
HOSTED = "VERCEL" in os.environ  # no disk, and nothing runs between requests
FEED_INTERVAL_S = int(os.environ.get("FEED_INTERVAL_S", "600" if HOSTED else "300"))
KEYS = [os.environ[k] for k in ("RAILRADAR_KEY", "RAILRADAR_KEY_2", "RAILRADAR_KEY_3") if os.environ.get(k)]
KEY_REQUESTS = 500  # a month for a free key. Used only until RailRadar tells
CONTACT = os.environ.get("PUSH_CONTACT", "mailto:admin@example.com")
REPORT_EVERY_S = 60
MAX_SUBSCRIPTIONS = 500
TIMETABLE_DAYS = 7
HISTORY_DAYS = 90  # the average hardly moves, and each train costs a request
HISTORY_RESERVE = 30  # past data uses only requests the live board can spare
FAST_INTERVAL_S = 300  # when more than FAST_RESERVE requests are left
FAST_RESERVE = 50
PROBE_S = 3600  # with every key used up, ask this often whether a new month has begun
RECHECK_S = 6 * 3600  # and this often for one used up key, while another still works
RETRY_S = 180  # after the first failure
SEED = Path(__file__).parent / "seed.json"  # boards of 2026-12-26 and 27, and past averages
SEED_VERSION = "2"  # 2 added how the delay builds up along each route
AHEAD_S = 8 * 3600
CHANCE_MIN = 60
RECORD_FROM_S, RECORD_TO_S = 27 * 86400, 26 * 3600  # RailRadar keeps 30 days. By 26 hours a run is over
RECORD_RESERVE = 52  # requests kept for visitors: the day just begun and 20 more. The rest goes to the recording
RECORD_FAILURES = 3  # in a row, then stop for the day
RECORD_MAX = 25 * len(KEYS)  # RailRadar allows each key 30 a minute


def now_s() -> int:
    return int(time.time())


def started(report: dict) -> str:
    """The day the train of a report left its first station."""
    return str(datetime.fromtimestamp(report["sched"], IST).date() - timedelta(days=report["day"] - 1))


class App:
    def __init__(self, url: str, feed: RailRadar | None):
        self.url, self.feed = url, feed
        self.failures: list[str] = []

    async def refresh(self) -> None:
        """Fetch trains if due. Called only when someone is looking or has alerts on, to save requests."""
        if not self.feed:
            return
        now = now_s()
        with connect(self.url) as store, store.locked():
            left, used_up = self._requests_left(store, now), self._used_up(store)
            gap = PROBE_S if used_up else min(FEED_INTERVAL_S, FAST_INTERVAL_S) if left > FAST_RESERVE else FEED_INTERVAL_S
            if now - int(store.get("tried_at")) < gap or (left < 1 and not used_up):
                return
            # Saved before asking, so no other server asks for the same and a failure cannot repeat at once.
            store.set("tried_at", now)
            self._load_left(store, now)
            old = now - int(store.get("timetable_at")) > TIMETABLE_DAYS * 86400 or not store.has_timetable()
            train = store.history_due(now - HISTORY_DAYS * 86400) if left - 2 > HISTORY_RESERVE else None
        self.failures = []
        board, timetable, past = await asyncio.gather(
            self._ask(self.feed.board(STATION)),
            self._ask(self.feed.timetable(STATION) if old and left > 1 else None),
            self._ask(self.feed.history(train, STATION) if train else None))
        with connect(self.url) as store, store.locked():
            self._seed(store)
            self._save_left(store, now)
            if timetable:
                store.save_timetable(timetable)
                store.set("timetable_at", now)
            elif old and store.has_timetable():
                store.set("timetable_at", now - (TIMETABLE_DAYS - 1) * 86400)  # last week's will do. Ask again tomorrow
            if board:
                store.save_board(board, now)
                store.set("board_at", now)
            else:
                store.set("last_failure", f"{datetime.fromtimestamp(now, IST):%Y-%m-%d %H:%M} {' | '.join(self.failures)}")
            if not board and not used_up and now - int(store.get("board_at")) < FRESH_S:
                store.set("tried_at", now - gap + RETRY_S)  # before the last good board gets too old
            if past:
                store.save_history(train["number"], past, now)

    async def _ask(self, call):
        """The answer, or None if there is no question or it failed. Whatever RailRadar sends, the page must go on."""
        try:
            return await call if call else None
        except Exception as e:
            log.warning("train feed failed: %r", e)
            self.failures.append(repr(e)[:200])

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
                self._load_left(store, now)
                n = max(0, min(RECORD_MAX, self._requests_left(store, now) - RECORD_RESERVE))
                saved = store.past_runs(now - RECORD_FROM_S)
                # Trains that people reported on come first: they show when the gate really moves.
                reports = [r | {"started": started(r)} for r in store.reports_due(now)]
                have = {(r["number"], r["started"]) for r in saved}
                first = {(r["number"], r["started"]): {"number": r["number"], "started": r["started"], "sched": r["sched"]}
                         for r in reports if (r["number"], r["started"]) not in have}
                due = list(first.values())[:n]
                runs = store.runs_between(now - RECORD_FROM_S, now - RECORD_TO_S)
                taken = [r | {"delay_min": 0, "cancelled": False} for r in due]
                due += record.choose(runs, saved + taken, n - len(due))
            failed = 0
            for run in due:
                if past := await self._ask(self.feed.past_run(run["number"], run["started"], STATION)):
                    store.save_past_run(run | past)
                failed = 0 if past else failed + 1
                if failed == RECORD_FAILURES:
                    break
            with store.locked():
                self._save_left(store, now)
                for r in reports:
                    if run := store.past_run(r["number"], r["started"]):
                        store.check_report(r["id"], (run["arr"], run["dep"]) if run["arr"] and run["dep"] else None)
            since = store.first_day_without_weather()
            yesterday = str(datetime.fromtimestamp(now, IST).date() - timedelta(days=1))
            if not since or since > yesterday:
                return
            try:
                if days := await record.weather(self.feed.client, since, yesterday):
                    store.save_days(days)
            except (httpx.HTTPError, KeyError, ValueError) as e:
                log.warning("weather failed: %r", e)

    # RailRadar says with every answer how many requests a key has left. For each key, meta holds that number (left),
    # when it said so (at), and how many it had (base) when its month began (since). The month does not begin on the 1st.
    def _keys(self, store: Store, now: int) -> list[dict]:
        new = {"left": KEY_REQUESTS, "base": KEY_REQUESTS, "since": now, "at": now}
        return [json.loads(store.get(f"key{i}", "null")) or new for i in range(len(self.feed.left))]

    def _load_left(self, store: Store, now: int) -> None:
        # A used up key goes first now and then. Otherwise nobody would notice its new month while the other key works.
        self.feed.expect = [key["left"] if key["left"] or now - key["at"] < RECHECK_S else math.inf
                            for key in self._keys(store, now)]
        self.feed.left = [None] * len(self.feed.left)

    def _save_left(self, store: Store, now: int) -> None:
        for i, (left, key) in enumerate(zip(self.feed.left, self._keys(store, now))):
            if left is None:
                continue
            if left > key["left"] + 5 or store.get(f"key{i}", "") == "":  # a new month, or a new key
                key = {"base": left, "since": now}
            store.set(f"key{i}", json.dumps(key | {"left": left, "at": now}))

    def _used_up(self, store: Store) -> bool:
        return not any(key["left"] for key in self._keys(store, 0))

    def _requests_left(self, store: Store, now: int) -> int:
        """Requests are released day by day, so one busy day cannot use up the month."""
        total = 0
        for key in self._keys(store, now):
            if not key["left"]:
                continue  # used up early, which must not hold back the other key
            days = (datetime.fromtimestamp(now, IST).date() - datetime.fromtimestamp(key["since"], IST).date()).days + 1
            total += math.ceil(key["base"] * min(days, 30) / 30) - (key["base"] - key["left"])
        return total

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
    try:
        with connect(core.url) as store:
            store.create_tables()
    except psycopg.OperationalError as e:
        log.warning("database failed: %s", e)  # the page still loads, and each request says 503 until it is back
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
    await app.state.core.refresh()
    return await run_in_threadpool(current, response)


def current(response: Response) -> dict:
    core: App = app.state.core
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
        "status": gate.status(now, reports, closures, ok, timings[0]),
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
            response.headers["Vercel-CDN-Cache-Control"] = "max-age=3600, stale-while-revalidate=3600, stale-if-error=86400"
        timings = store.timings()
        week, habits = [], store.habits()
        for day in range(7):
            start = int((today + timedelta(days=(day - today.weekday()) % 7)).timestamp())
            trains = store.timetable_trains(start - 3600, start + 90000, habits)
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
        side = gate.SHUT_KINDS if body.kind in gate.SHUT_KINDS else gate.OPEN_KINDS
        if any(r.kind in side and (r.device == device or r.ip == ip) for r in store.reports_since(now - gate.REPORT_TTL_S)):
            return  # already counted. Repeating it must not outvote other people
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
        known = {x["endpoint"] for x in store.subscriptions()}
        if s.endpoint not in known and len(known) >= MAX_SUBSCRIPTIONS:
            raise HTTPException(503)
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
