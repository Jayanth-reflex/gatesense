from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from tracker import main
from tracker.feed import IST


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


@pytest.fixture
def client(url, tmp_path, monkeypatch):
    monkeypatch.setenv("POSTGRES_URL", url)
    monkeypatch.setattr(main, "DATA", tmp_path)
    monkeypatch.setattr(main, "SEED", tmp_path / "none")
    monkeypatch.setattr(main, "HISTORY_RESERVE", 1000)
    monkeypatch.delenv("RAILRADAR_KEY", raising=False)
    with TestClient(main.app) as c:
        yield c


def test_without_a_feed_it_says_not_sure(client):
    s = client.get("/api/state").json()
    assert s["status"]["state"] == "not_sure" and s["closures"] == []


def test_feed_drives_status_and_is_not_called_again_too_soon(client):
    feed = main.app.state.core.feed = FakeFeed()
    s = client.get("/api/state").json()
    assert s["status"]["state"] == "likely_shut" and s["closures"][0]["trains"] == ["Here"]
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
