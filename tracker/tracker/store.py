"""SQLite storage."""

import sqlite3
from statistics import median

from .feed import occurrences
from .gate import CLEAR_S, LEAD_S, Report, Train

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS timetable (
  number TEXT PRIMARY KEY, name TEXT, arr TEXT, dep TEXT, days TEXT);
CREATE TABLE IF NOT EXISTS runs (
  number TEXT, sched INTEGER, name TEXT, arr INTEGER, dep INTEGER,
  delay_min INTEGER, live INTEGER, cancelled INTEGER, updated INTEGER,
  PRIMARY KEY (number, sched));
CREATE TABLE IF NOT EXISTS reports (
  id INTEGER PRIMARY KEY, at INTEGER, kind TEXT, source TEXT, device TEXT, ip TEXT,
  error_s INTEGER, sample_s INTEGER, live INTEGER, unscheduled INTEGER);
CREATE INDEX IF NOT EXISTS reports_at ON reports (at);
CREATE TABLE IF NOT EXISTS subscriptions (
  endpoint TEXT PRIMARY KEY, p256dh TEXT, auth TEXT, lang TEXT,
  days TEXT, from_min INTEGER, to_min INTEGER,
  alerted TEXT DEFAULT '', waiting_since INTEGER);
"""
FRESH_S = 900
SAME_RUN_S = 6 * 3600
BOARD_BACK_S = 2 * 3600  # the board may drop trains scheduled longer ago than this, even if they are still to come
MIN_RUNS = 5
MIN_SAMPLES = 10


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def dump(self) -> bytes:
        return self.db.serialize()

    def load(self, data: bytes) -> None:
        self.db.deserialize(data)

    # meta
    def get(self, key: str, default: str = "0") -> str:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set(self, key: str, value) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, str(value)))

    # trains
    def save_timetable(self, rows: list[dict]) -> None:
        self.db.execute("BEGIN")
        self.db.execute("DELETE FROM timetable")
        self.db.executemany(
            "INSERT OR REPLACE INTO timetable VALUES (:number, :name, :arr, :dep, :days)", rows)
        self.db.execute("COMMIT")

    def save_board(self, rows: list[dict], now: int) -> None:
        for r in rows:
            # Scheduled time is worked out from a rounded delay, so reuse the first one seen for a run.
            same = self.db.execute(
                "SELECT sched FROM runs WHERE number = ? AND abs(sched - ?) < ?",
                (r["number"], r["sched"], SAME_RUN_S)).fetchone()
            self.db.execute(
                "INSERT OR REPLACE INTO runs VALUES "
                "(:number, :sched, :name, :arr, :dep, :delay_min, :live, :cancelled, :now)",
                r | {"now": now, "sched": same["sched"] if same else r["sched"]})

    def feed_ok(self, now: int) -> bool:
        return now - int(self.get("board_at")) <= FRESH_S and self.has_timetable()

    def has_timetable(self) -> bool:
        return self.db.execute("SELECT 1 FROM timetable LIMIT 1").fetchone() is not None

    def usual_delays(self) -> dict[str, int]:
        delays: dict[str, list[int]] = {}
        for r in self.db.execute("SELECT number, delay_min FROM runs WHERE live = 1 ORDER BY sched DESC"):
            delays.setdefault(r["number"], []).append(r["delay_min"])
        return {n: round(median(d[:20])) for n, d in delays.items() if len(d) >= MIN_RUNS}

    def trains(self, start: int, end: int, now: int) -> list[Train]:
        """Trains expected at the station between start and end, best estimate for each."""
        usual = self.usual_delays()
        out = []
        seen: dict[str, list[int]] = {}
        board_at = int(self.get("board_at"))
        for r in self.db.execute("SELECT * FROM runs WHERE dep >= ?", (start - 86400,)).fetchall():
            late = usual.get(r["number"])
            seen.setdefault(r["number"], []).append(r["sched"])
            if r["cancelled"]:
                continue
            if r["updated"] < board_at < r["arr"] and r["sched"] > board_at - BOARD_BACK_S:
                continue  # gone from the newest board, so it passed earlier than expected
            known = r["live"] or r["delay_min"]  # a train still waiting at its origin can already be late
            shift = 0 if known else (late or 0) * 60
            out.append(Train(
                r["number"], r["name"], r["sched"], r["arr"] + shift, r["dep"] + shift,
                live=bool(r["live"]) and now - r["updated"] <= FRESH_S,
                delay_min=r["delay_min"] if known else None, usual_delay_min=late))
        for row in self.db.execute("SELECT * FROM timetable").fetchall():
            late = usual.get(row["number"])
            shift = (late or 0) * 60
            for arr, dep in occurrences(dict(row), start - 43200, end):
                if any(abs(dep - s) < SAME_RUN_S for s in seen.get(row["number"], [])):
                    continue  # the live board already has this run
                out.append(Train(row["number"], row["name"], dep, arr + shift, dep + shift,
                                 live=False, usual_delay_min=late))
        return sorted((t for t in out if t.dep >= start and t.arr <= end), key=lambda t: t.arr)

    def timetable_trains(self, start: int, end: int) -> list[Train]:
        return [Train(r["number"], r["name"], dep, arr, dep, live=False)
                for r in self.db.execute("SELECT * FROM timetable").fetchall()
                for arr, dep in occurrences(dict(r), start, end)]

    # reports
    def add_report(self, r: Report, judged: dict) -> None:
        self.db.execute(
            "INSERT INTO reports (at, kind, source, device, ip, error_s, sample_s, live, unscheduled) "
            "VALUES (:at, :kind, 'person', :device, :ip, :error_s, :sample_s, :live, :unscheduled)",
            vars(r) | judged)

    def reports_since(self, at: int) -> list[Report]:
        rows = self.db.execute("SELECT at, kind, device, ip FROM reports WHERE at >= ? ORDER BY at, id", (at,))
        return [Report(**dict(r)) for r in rows]

    def timings(self) -> tuple[int, int]:
        """Learned lead and clearing time, or the starting guesses."""
        out = []
        for kind, default in (("just_shut", LEAD_S), ("just_opened", CLEAR_S)):
            rows = self.db.execute(
                "SELECT sample_s FROM reports WHERE kind = ? AND live = 1 ORDER BY at DESC LIMIT 50",
                (kind,)).fetchall()
            out.append(round(median(r["sample_s"] for r in rows)) if len(rows) >= MIN_SAMPLES else default)
        return out[0], out[1]

    def accuracy(self, now: int) -> dict:
        row = self.db.execute(
            "SELECT count(*) AS taps, coalesce(sum(abs(error_s) <= 180), 0) AS close FROM reports "
            "WHERE at >= ? AND kind IN ('just_shut', 'just_opened')", (now - 30 * 86400,)).fetchone()
        return dict(row)

    def unscheduled_by_hour(self, now: int) -> dict[int, int]:
        """For each hour (IST), on how many of the last 60 days a report had no train to explain it."""
        rows = self.db.execute(
            "SELECT (at + 19800) / 3600 % 24 AS hour, count(DISTINCT (at + 19800) / 86400) AS days "
            "FROM reports WHERE unscheduled = 1 AND at >= ? GROUP BY hour", (now - 60 * 86400,))
        return {r["hour"]: r["days"] for r in rows}

    # subscriptions
    def subscribe(self, s: dict) -> None:
        self.db.execute(
            "INSERT INTO subscriptions (endpoint, p256dh, auth, lang, days, from_min, to_min, waiting_since) "
            "VALUES (:endpoint, :p256dh, :auth, :lang, :days, :from_min, :to_min, :waiting_since) "
            "ON CONFLICT (endpoint) DO UPDATE SET lang = :lang, days = :days, from_min = :from_min, "
            "to_min = :to_min, waiting_since = coalesce(:waiting_since, waiting_since)", s)

    def subscriptions(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM subscriptions")]

    def update_subscription(self, endpoint: str, column: str, value) -> None:
        assert column in ("alerted", "waiting_since")
        self.db.execute(f"UPDATE subscriptions SET {column} = ? WHERE endpoint = ?", (value, endpoint))

    def unsubscribe(self, endpoint: str) -> None:
        self.db.execute("DELETE FROM subscriptions WHERE endpoint = ?", (endpoint,))
