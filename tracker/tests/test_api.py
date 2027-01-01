import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from tracker import main, record
from tracker.feed import IST, RailRadar


class FakeFeed:
    """Same shape as RailRadar.timetable() and .board()."""

    def __init__(self):
        self.calls = 0

    async def timetable(self, station):
        self.calls += 1
        t = datetime.now(IST) + timedelta(hours=3)
        return [{"number": "9", "name": "Later", "arr": f"{t:%H:%M}", "dep": f"{t:%H:%M}", "days": "0123456",
                 "type": "Suburban", "source": "A", "destination": "B", "halt": True, "day": 1}]

    async def board(self, station):
        self.calls += 1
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


def test_monthly_limit_stops_requests(client, monkeypatch):
    monkeypatch.setattr(main, "FEED_MONTHLY_LIMIT", 1)
    feed = main.app.state.core.feed = FakeFeed()
    client.get("/api/state")
    assert feed.calls == 1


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
    first = int(datetime(2026, 12, 1, 9, tzinfo=IST).timestamp())
    assert core._requests_left(store, first) == 17
    store.set("requests:2026-12", 17)
    assert core._requests_left(store, first) == 0
    assert core._requests_left(store, first + 86400) == 16
    assert core._requests_left(store, first + 30 * 86400) == 483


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
    assert int(store.get(core._month(main.now_s()))) == before + 5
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
    monkeypatch.setattr(main, "HISTORY_RESERVE", 30)
    sched = main.now_s() - 10800
    judged = {"error_s": 0, "number": "9", "sched": sched, "live": True, "unscheduled": False}
    calls = []
    for i in range(2):
        store.add_report(main.gate.Report(sched + i, "just_shut", "a", "a"), judged)
        store.set("tried_at", 0)
        before = core.feed.calls
        client.get("/api/state")
        calls.append(core.feed.calls - before)
    assert calls == [2, 1]  # the board and the run, then only the board
    assert store.db.execute("SELECT count(*) AS n FROM reports WHERE checked").fetchone()["n"] == 2
    assert len(store.past_runs(0)) == 1


def test_a_refused_key_is_swapped_at_once_and_stays_swapped():
    used, spent = [], {"a"}

    def answer(request):
        key = request.headers["authorization"][-1]
        used.append(key)
        return httpx.Response(429 if key in spent else 200, json={"data": {}})
    feed = RailRadar(["a", "b"], httpx.AsyncClient(transport=httpx.MockTransport(answer)))

    async def calls():
        await feed._get("/x")
        await feed._get("/x")
        assert used == ["a", "b", "b"]
        spent.add("b")
        spent.remove("a")
        await feed._get("/x")
        assert used[3:] == ["b", "a"]
        spent.add("a")
        with pytest.raises(httpx.HTTPStatusError):  # both used up: one try each
            await feed._get("/x")
        assert used[5:] == ["a", "b"]
    asyncio.run(calls())
