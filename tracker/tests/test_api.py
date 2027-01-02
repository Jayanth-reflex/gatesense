import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from tracker import main, record
from tracker.feed import IST, RailRadar, parse_board


class FakeFeed:
    """Same shape as RailRadar.timetable() and .board()."""

    def __init__(self):
        self.calls = 0
        self.left = [None]
        self.says = None  # requests left, by RailRadar

    async def timetable(self, station):
        self.calls += 1
        t = datetime.now(IST) + timedelta(hours=3)
        return [{"number": "9", "name": "Later", "arr": f"{t:%H:%M}", "dep": f"{t:%H:%M}", "days": "0123456",
                 "type": "Suburban", "source": "A", "destination": "B", "halt": True, "day": 1}]

    async def board(self, station):
        self.calls += 1
        self.left = [self.says]
        now = main.now_s()
        return [{"number": "1", "name": "Here", "sched": now, "arr": now, "dep": now + 60,
                 "delay_min": 0, "live": True, "cancelled": False, "left": False, "here": True}]

    async def history(self, train, station):
        self.calls += 1
        return {"delay": 20, "on_time": 40.0, "past": [[60, 5], [0, 20]], "south": True}

    async def past_run(self, number, date, station):
        self.calls += 1
        return {"cancelled": False, "delay_min": 5, "arr": None, "dep": None, "stops": []}


@pytest.fixture
def client(url, tmp_path, monkeypatch):
    monkeypatch.setenv("POSTGRES_URL", url)
    monkeypatch.setattr(main, "DATA", tmp_path)
    monkeypatch.setattr(main, "SEED", tmp_path / "none")
    monkeypatch.setattr(main, "HISTORY_RESERVE", 1000)
    monkeypatch.setattr(main, "KEYS", [])
    monkeypatch.setattr(main, "RECORD_MAX", 25)
    with TestClient(main.app) as c:
        yield c


def test_without_a_feed_it_says_not_sure(client):
    s = client.get("/api/state").json()
    assert s["status"]["state"] == "not_sure" and s["closures"] == []


def test_feed_drives_status_and_is_not_called_again_too_soon(client):
    feed = main.app.state.core.feed = FakeFeed()
    s = client.get("/api/state").json()
    assert s["status"]["state"] == "likely_shut" and s["closures"][0]["trains"] == ["1 Here"]
    assert len(s["chance"]) == 61 and s["chance"][0] == 1 and s["chance"][60] == 0
    client.get("/api/state")
    assert feed.calls == 2


def test_used_up_keys_are_asked_once_an_hour_until_a_new_month(client, store):
    feed = main.app.state.core.feed = FakeFeed()
    feed.says = 0
    client.get("/api/state")
    client.get("/api/state")
    asked = feed.calls
    store.set("tried_at", main.now_s() - main.PROBE_S + 60)
    client.get("/api/state")
    assert feed.calls == asked
    store.set("tried_at", main.now_s() - main.PROBE_S)
    feed.says = 499
    client.get("/api/state")
    assert feed.calls == asked + 1
    assert main.app.state.core._requests_left(store, main.now_s()) == 17


def test_report_changes_status_and_is_rate_limited(client):
    assert client.post("/api/report", json={"kind": "shut"}).status_code == 204
    r = client.get("/api/state")
    assert r.json()["status"]["state"] == "shut" and r.headers["cache-control"] == "no-store"
    assert client.post("/api/report", json={"kind": "open"}).status_code == 429


def test_insights_and_subscribe_validation(client):
    main.app.state.core.feed = FakeFeed()
    client.get("/api/state")
    s = client.get("/api/insights").json()
    assert len(s["week"]) == 7 and all(len(d["minutes"]) == 144 for d in s["week"])
    assert sum(d["closures"] for d in s["week"]) == 7 and s["trains"][0]["source"] == "A"
    body = {"endpoint": "https://10.0.0.1/x", "keys": {"p256dh": "a", "auth": "b"},
            "lang": "en", "days": "01", "from_min": 0, "to_min": 60}
    assert client.post("/api/subscribe", json=body).status_code == 422
    assert client.post("/api/subscribe", json=body | {"endpoint": "https://fcm.googleapis.com/x"}).status_code == 204


def test_requests_are_released_day_by_day(client, store):
    core = main.app.state.core
    core.feed = FakeFeed()
    first = int(datetime(2026, 12, 20, 9, tzinfo=IST).timestamp())

    def saved(left, now):
        core.feed.left = left
        core._save_left(store, now)
        return core._requests_left(store, now)
    assert core._requests_left(store, first) == 17
    assert saved([500], first) == 17 and saved([483], first) == 0
    assert core._requests_left(store, first + 86400) == 17 and core._requests_left(store, first + 40 * 86400) == 483
    assert saved([499], first + 20 * 86400) == 17  # more than before: a new month began
    core.feed.left = [499, 0]
    assert saved([499, 0], first + 20 * 86400) == 17  # a key used up early does not hold back the other


def test_past_averages_use_only_spare_requests(client, store, monkeypatch):
    core = main.app.state.core
    core.feed = FakeFeed()
    monkeypatch.setattr(core, "_requests_left", lambda store, now: 40)
    monkeypatch.setattr(main, "HISTORY_RESERVE", 39)
    client.get("/api/state")
    assert core.feed.calls == 2
    store.set("tried_at", 0)
    monkeypatch.setattr(main, "HISTORY_RESERVE", 30)
    client.get("/api/state")
    assert core.feed.calls == 4
    assert client.get("/api/insights").json()["trains"][0]["usual"] == 20


def test_failed_or_odd_answers_cost_one_request_and_never_break_the_page(client, store):
    feed = main.app.state.core.feed = FakeFeed()
    for answer in (None, {"trains": [{"train": None, "live": None}]}, httpx.ReadTimeout("slow")):
        async def board(station):
            feed.calls += 1
            if isinstance(answer, Exception):
                raise answer
            return parse_board(answer)
        feed.board = board
        store.set("tried_at", 0)
        feed.calls = 0
        assert [client.get("/api/state").status_code for _ in range(3)] == [200] * 3
        assert feed.calls <= 2  # the board, and the timetable the first time


def test_a_failed_timetable_does_not_stop_the_board(client, store):
    feed = main.app.state.core.feed = FakeFeed()
    client.get("/api/state")
    feed.timetable = None  # calling it is an error
    store.set("timetable_at", 0)
    for tried in (1, 0):
        store.set("tried_at", 0)
        store.set("board_at", 0)
        calls = feed.calls

        async def timetable(station):
            feed.calls += 1
            raise httpx.ReadTimeout("slow")
        feed.timetable = timetable
        assert client.get("/api/state").json()["feed"]["ok"]
        assert feed.calls - calls == 1 + tried  # last week's timetable will do until tomorrow


def test_servers_at_the_same_time_ask_once(url, store):
    feed = FakeFeed()
    apps = [main.App(url, feed) for _ in range(4)]

    async def go():
        await asyncio.gather(*(a.refresh() for a in apps))
    asyncio.run(go())
    assert feed.calls == 2


def test_recording_goes_on_after_a_failure_and_stops_after_three(client, store, monkeypatch):
    core = main.app.state.core
    core.feed = FakeFeed()
    client.get("/api/state")
    monkeypatch.setattr(core, "_requests_left", lambda store, now: 1000)
    answers = [1, 0, 0, 1, 0, 0, 0, 1]

    async def past_run(number, date, station):
        core.feed.calls += 1
        if not answers.pop(0):
            raise httpx.ReadTimeout("slow")
        return {"cancelled": False, "delay_min": 5, "arr": None, "dep": None, "stops": []}
    core.feed.past_run = past_run

    async def weather(client, start, end):
        return []
    monkeypatch.setattr(record, "weather", weather)
    core.feed.client = None
    client.get("/api/record")
    assert answers == [1] and len(store.past_runs(0)) == 2


def test_repeating_a_report_does_not_outvote_others(client, store):
    now = main.now_s()
    judged = dict.fromkeys(("error_s", "number", "sched", "live", "unscheduled"))
    client.post("/api/report", json={"kind": "shut"})
    store.db.execute("UPDATE reports SET at = at - 120")
    for who in "xy":
        store.add_report(main.gate.Report(now - 60, "open", who, who), judged)
    assert client.get("/api/state").json()["status"]["state"] == "open"
    assert client.post("/api/report", json={"kind": "just_shut"}).status_code == 204
    assert client.get("/api/state").json()["status"]["state"] == "open"


def test_the_page_loads_without_a_database(monkeypatch, tmp_path):
    monkeypatch.setenv("POSTGRES_URL", "postgresql://localhost:1/none")
    monkeypatch.setattr(main, "DATA", tmp_path)
    monkeypatch.setattr(main, "KEYS", [])
    with TestClient(main.app) as c:
        assert c.get("/").status_code == 200 and c.get("/api/state").status_code == 503


def test_seed_loads_once_and_never_replaces_newer_runs(client, store, monkeypatch):
    monkeypatch.undo()
    core = main.app.state.core
    core._seed(store)
    assert store.get("seeded") == main.SEED_VERSION and len(store.delays()) > 90
    assert store.forecast_errors()["timetable"]["n"] > 0


def test_database_going_down_is_reported(client, monkeypatch):
    core = main.app.state.core
    monkeypatch.setattr(core, "url", "postgresql://localhost:1/none")
    assert client.get("/api/state").status_code == 503
    assert client.post("/api/report", json={"kind": "open"}).status_code == 503


def test_two_reports_at_once_from_one_person_count_once(client):
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: client.post("/api/report", json={"kind": "shut"}).status_code, range(8)))
    assert sorted(codes) == [204] + [429] * 7


def test_recording_runs_once_a_day_and_leaves_requests_for_visitors(client, store, monkeypatch):
    core = main.app.state.core
    core.feed = FakeFeed()
    core.feed.client = None

    async def weather(client, start, end):
        return [{"day": start, "weather_code": 3, "rain_mm": 0}]
    monkeypatch.setattr(record, "weather", weather)
    client.get("/api/state")  # loads the timetable
    monkeypatch.setattr(core, "_requests_left", lambda store, now: main.RECORD_RESERVE + 5)
    before = core.feed.calls
    client.get("/api/record")
    client.get("/api/record")
    rows = store.db.execute("SELECT * FROM past_runs").fetchall()
    assert core.feed.calls == before + 5 and len(rows) == 5 and rows[0]["delay_min"] == 5
    assert store.db.execute("SELECT count(*) AS n FROM days").fetchone()["n"] == 1
    store.set("recorded_on", "")
    monkeypatch.setattr(core, "_requests_left", lambda store, now: main.RECORD_RESERVE)
    client.get("/api/record")
    assert core.feed.calls == before + 5


def test_recording_spreads_over_days_then_trains():
    day = 86400
    runs = [{"number": n, "started": str(d), "sched": d * day, "delay_min": 0, "cancelled": False}
            for n in "abc" for d in range(1, 4)]
    picked = record.choose(runs, [runs[0]], 5)  # train a on day 1 is saved
    assert runs[0] not in picked and len({(r["number"], r["started"]) for r in picked}) == 5
    assert sorted(r["sched"] // day for r in [runs[0]] + picked) == [1, 1, 2, 2, 3, 3]
    assert {r["number"] for r in picked[:2]} == {"b", "c"}
    empty = [r | {"delay_min": None} for r in runs[:2]]  # train a never has an answer
    assert {r["number"] for r in record.choose(runs, empty, 9)} == {"b", "c"}


def test_checking_a_report_keeps_the_run_and_never_asks_twice(client, store, monkeypatch):
    core = main.app.state.core
    core.feed = FakeFeed()
    monkeypatch.setattr(core, "_requests_left", lambda store, now: 100)
    client.get("/api/state")
    sched = main.now_s() - 27 * 3600
    judged = {"error_s": 0, "number": "9", "sched": sched, "live": True, "unscheduled": False}
    core.feed.client = None
    monkeypatch.setattr(record, "choose", lambda runs, saved, n: [])

    async def weather(client, start, end):
        return []
    monkeypatch.setattr(record, "weather", weather)
    calls = []
    for i in range(2):
        store.add_report(main.gate.Report(sched + i, "just_shut", "a", "a"), judged)
        store.set("recorded_on", "")
        before = core.feed.calls
        client.get("/api/record")
        calls.append(core.feed.calls - before)
    assert calls == [1, 0]
    assert store.db.execute("SELECT count(*) AS n FROM reports WHERE checked").fetchone()["n"] == 2
    assert len(store.past_runs(0)) == 1


def test_a_used_up_key_is_noticed_again_while_the_other_works(url, store):
    left, used = {"a": 300, "b": 0}, []

    def answer(request):
        key = request.headers["authorization"][-1]
        used.append(key)
        ok = left[key] > 0
        left[key] -= ok
        return httpx.Response(200 if ok else 429, json={"data": {"trains": []}},
                              headers={"X-RateLimit-Remaining-Month": str(left[key])})
    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    now = main.now_s()
    store.set("key0", '{"left": 300, "base": 300, "since": %d, "at": %d}' % (now, now))
    store.set("key1", '{"left": 0, "base": 0, "since": %d, "at": %d}' % (now, now))

    def refresh():
        used.clear()
        store.set("tried_at", 0)
        asyncio.run(main.App(url, RailRadar(["a", "b"], client)).refresh())
        return set(used)
    assert refresh() == {"a"}
    store.set("key1", '{"left": 0, "base": 0, "since": %d, "at": %d}' % (now, now - main.RECHECK_S))
    left["b"] = 500
    assert "b" in refresh()
    assert json.loads(store.get("key1"))["base"] >= 498 and json.loads(store.get("key0"))["base"] == 300
    assert "empty board" in store.get("last_failure")


def test_a_new_key_is_used_while_the_others_are_used_up(url, store):
    used = []

    def answer(request):
        used.append(request.headers["authorization"][-1])
        return httpx.Response(200, json={"data": {"trains": []}}, headers={"X-RateLimit-Remaining-Month": "499"})
    now = main.now_s()
    for i in range(2):
        store.set(f"key{i}", '{"left": 0, "base": 0, "since": %d, "at": %d}' % (now, now))
    store.set("tried_at", now - main.FEED_INTERVAL_S)
    feed = RailRadar(["a", "b", "c"], httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    asyncio.run(main.App(url, feed).refresh())
    assert set(used) == {"c"} and json.loads(store.get("key2"))["left"] == 499


def test_a_refused_key_is_swapped_at_once_and_stays_swapped():
    used, spent = [], {"a"}
    left = {"a": 90, "b": 80}

    def answer(request):
        key = request.headers["authorization"][-1]
        used.append(key)
        return httpx.Response(429 if key in spent else 200, json={"data": {}},
                              headers={"X-RateLimit-Remaining-Month": str(0 if key in spent else left[key])})
    feed = RailRadar(["a", "b"], httpx.AsyncClient(transport=httpx.MockTransport(answer)))

    async def calls():
        await feed._get("/x")
        await feed._get("/x")
        assert used == ["a", "b", "b"]
        assert feed.left == [0, 80]
        spent.add("b")
        spent.remove("a")
        await feed._get("/x")
        assert used[3:] == ["b", "a"] and feed.left == [90, 0]
        spent.add("a")
        with pytest.raises(httpx.HTTPStatusError):  # both used up: one try each
            await feed._get("/x")
        assert used[5:] == ["a", "b"]
    asyncio.run(calls())
