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
        return [{"number": "9", "name": "Later", "arr": f"{t:%H:%M}", "dep": f"{t:%H:%M}", "days": "0123456"}]

    async def board(self, station):
        self.calls += 1
        now = main.now_s()
        return [{"number": "1", "name": "Here", "sched": now, "arr": now, "dep": now + 60,
                 "delay_min": 0, "live": True, "cancelled": False}]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA", tmp_path)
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
    client.get("/api/state")
    assert feed.calls == 2


def test_monthly_limit_stops_requests(client, monkeypatch):
    monkeypatch.setattr(main, "FEED_MONTHLY_LIMIT", 1)
    feed = main.app.state.core.feed = FakeFeed()
    client.get("/api/state")
    assert feed.calls == 1


def test_report_changes_status_and_is_rate_limited(client):
    assert client.post("/api/report", json={"kind": "shut"}).status_code == 204
    assert client.get("/api/state").json()["status"]["state"] == "shut"
    assert client.post("/api/report", json={"kind": "open"}).status_code == 429


def test_pattern_and_subscribe_validation(client):
    main.app.state.core.feed = FakeFeed()
    client.get("/api/state")
    hours = client.get("/api/pattern?day=0").json()["hours"]
    assert len(hours) == 24 and sum(h["closures"] for h in hours) == 1
    body = {"endpoint": "https://10.0.0.1/x", "keys": {"p256dh": "a", "auth": "b"},
            "lang": "en", "days": "01", "from_min": 0, "to_min": 60}
    assert client.post("/api/subscribe", json=body).status_code == 422
    assert client.post("/api/subscribe", json=body | {"endpoint": "https://fcm.googleapis.com/x"}).status_code == 204


def test_requests_are_released_day_by_day(client, monkeypatch):
    core = main.app.state.core
    first = int(datetime(2026, 12, 1, 9, tzinfo=IST).timestamp())
    assert core._requests_left(first) == 17
    core.store.set("requests:2026-12", 17)
    assert core._requests_left(first) == 0
    assert core._requests_left(first + 86400) == 16
    assert core._requests_left(first + 30 * 86400) == 483
