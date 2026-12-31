import json
import sqlite3

import httpx

from tracker.copy_blob import copy
from tracker.gate import Report

OLD = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE timetable (number TEXT PRIMARY KEY, name TEXT, arr TEXT, dep TEXT, days TEXT);
CREATE TABLE train_info (number TEXT PRIMARY KEY, type TEXT, source TEXT, destination TEXT, halt INTEGER, day INTEGER);
CREATE TABLE history (number TEXT PRIMARY KEY, delay INTEGER, on_time REAL, at INTEGER);
CREATE TABLE forecasts (number TEXT, sched INTEGER, at INTEGER, dep INTEGER, live INTEGER);
CREATE TABLE departures (number TEXT, sched INTEGER, dep INTEGER);
CREATE TABLE runs (number TEXT, sched INTEGER, name TEXT, arr INTEGER, dep INTEGER,
  delay_min INTEGER, live INTEGER, cancelled INTEGER, updated INTEGER);
CREATE TABLE reports (id INTEGER PRIMARY KEY, at INTEGER, kind TEXT, source TEXT, device TEXT, ip TEXT,
  error_s INTEGER, sample_s INTEGER, live INTEGER, unscheduled INTEGER);
CREATE TABLE subscriptions (endpoint TEXT PRIMARY KEY, p256dh TEXT, auth TEXT, lang TEXT,
  days TEXT, from_min INTEGER, to_min INTEGER, alerted TEXT DEFAULT '', waiting_since INTEGER);
INSERT INTO meta VALUES ('board_at', '1000'), ('salt', 'abc');
INSERT INTO history VALUES ('1', 12, 40.5, 900), ('2', NULL, NULL, 900);
INSERT INTO runs VALUES ('1', 100, 'Express', 160, 220, 1, 1, 0, 90);
INSERT INTO reports VALUES (7, 500, 'shut', 'person', 'd', 'i', NULL, NULL, NULL, 1);
"""


def test_everything_is_copied_once(store):
    old = sqlite3.connect(":memory:")
    old.executescript(OLD)
    calls = []

    def blob(request):
        calls.append(request)
        return httpx.Response(200, content=old.serialize())

    client = httpx.Client(transport=httpx.MockTransport(blob))
    copy(store, "vercel_blob_rw_Store1_secret", client)
    assert calls[0].url.host == "store1.private.blob.vercel-storage.com"
    assert store.get("board_at") == "1000" and store.get("salt", "") == "abc"
    assert json.loads(store.get("blob_copied"))["history"] == 2
    run = store.db.execute("SELECT * FROM runs").fetchone()
    assert run["live"] is True and run["cancelled"] is False and run["dep"] == 220
    # A new report must not reuse an old number.
    store.add_report(Report(600, "open", "d", "i"), {"error_s": None, "sample_s": None, "live": None, "unscheduled": False})
    assert [r["id"] for r in store.db.execute("SELECT id FROM reports ORDER BY id")] == [7, 8]
    store.set("board_at", 2000)
    copy(store, "vercel_blob_rw_Store1_secret", client)
    assert len(calls) == 1 and store.get("board_at") == "2000"
