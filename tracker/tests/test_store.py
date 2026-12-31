from datetime import datetime

import pytest

from tracker.feed import IST, parse_board, parse_history, parse_timetable
from tracker.gate import Report
from tracker.store import connect

NOON = int(datetime(2026, 12, 23, 12, tzinfo=IST).timestamp())  # a Wednesday


def board_item(number, expected, delay=0, kind="upcoming"):
    return {"train": {"number": number, "name": "T" + number},
            "live": {"type": kind, "expectedArrivalTime": expected, "expectedDepartureTime": expected,
                     "delayMinutes": delay}}


def timetable_item(number, arr, dep, days, day=1):
    return {"train": {"number": number, "name": "T" + number, "runDays": days},
            "stop": {"arrival": arr, "departure": dep, "arrivalDay": day, "departureDay": day}}


def test_timetable_days_shift_for_overnight_trains():
    rows = parse_timetable({"trains": [timetable_item("1", "04:38", "04:40", ["tue", "sun"], day=2)]})
    assert rows[0]["days"] == "02"  # leaves Tue and Sun, passes Bolarum Wed and Mon


def test_live_time_replaces_timetable_and_is_not_doubled(store):
    store.save_timetable(parse_timetable({"trains": [timetable_item("1", "13:00", "13:01", ["wed"])]}))
    (t,) = store.trains(NOON, NOON + 7200, NOON)
    assert not t.live and t.dep == NOON + 3660
    # Two polls whose rounded delays disagree by a minute are still one train.
    store.save_board(parse_board({"trains": [board_item("1", "2026-12-23T13:21:00+05:30", 20)]}), NOON)
    store.save_board(parse_board({"trains": [board_item("1", "2026-12-23T13:23:00+05:30", 21)]}), NOON)
    (t,) = store.trains(NOON, NOON + 7200, NOON)
    assert t.live and t.delay_min == 21 and t.dep == NOON + 4980


def test_cancelled_train_is_removed(store):
    store.save_timetable(parse_timetable({"trains": [timetable_item("1", "13:00", "13:01", ["wed"])]}))
    store.save_board(parse_board({"trains": [board_item("1", "2026-12-23T13:01:00+05:30", 0, "cancelled")]}), NOON)
    assert store.trains(NOON, NOON + 7200, NOON) == []


def test_train_that_left_the_board_early_is_dropped(store):
    item = {"trains": [board_item("1", "2026-12-23T13:21:00+05:30", 20)]}
    store.save_board(parse_board(item), NOON)
    store.set("board_at", NOON)
    assert len(store.trains(NOON, NOON + 7200, NOON)) == 1
    store.set("board_at", NOON + 4200)  # 13:10, a newer board without it
    assert store.trains(NOON + 4200, NOON + 7200, NOON + 4200) == []


def test_very_late_train_missing_from_the_board_is_kept(store):
    store.save_board(parse_board({"trains": [board_item("1", "2026-12-23T15:00:00+05:30", 178)]}), NOON)
    store.set("board_at", NOON + 9000)  # 14:30, over 2 hours after it was due
    assert len(store.trains(NOON + 9000, NOON + 14400, NOON + 9000)) == 1


def test_usual_delay_fills_in_without_live_data(store):
    store.save_timetable(parse_timetable({"trains": [timetable_item("1", "13:00", "13:01", ["wed"])]}))
    for d in range(18, 23):
        store.save_board(parse_board({"trains": [board_item("1", f"2026-12-{d}T13:16:00+05:30", 15)]}), NOON)
    (t,) = store.trains(NOON, NOON + 7200, NOON)
    assert not t.live and t.usual_delay_min == 15 and t.dep == NOON + 3660 + 900
    # The board listing it without live data must not lose or double the usual delay.
    store.save_board(parse_board({"trains": [board_item("1", "2026-12-23T13:01:00+05:30", 0, "scheduled")]}), NOON)
    (t,) = store.trains(NOON, NOON + 7200, NOON)
    assert not t.live and t.dep == NOON + 3660 + 900


def test_train_not_started_is_not_live(store):
    store.save_board(parse_board({"trains": [
        board_item("1", "2026-12-23T13:01:00+05:30", 0, "not-started"),
        board_item("2", "2026-12-23T13:30:00+05:30", 52, "not-started")]}), NOON)
    on_time, late = store.trains(NOON, NOON + 7200, NOON)
    assert not on_time.live and on_time.delay_min is None
    assert not late.live and late.delay_min == 52
    assert store.db.execute("SELECT count(*) AS n FROM runs WHERE live").fetchone()["n"] == 0


def test_departed_train_uses_its_real_departure():
    item = board_item("1", "2026-12-23T13:15:00+05:30", 14, "departed")
    item["live"]["departedAt"] = "2026-12-23T13:17:55+05:30"
    (row,) = parse_board({"trains": [item]})
    assert row["dep"] == NOON + 4675 and row["live"]


def test_empty_board_is_an_error():
    with pytest.raises(ValueError):
        parse_board({"trains": []})


def test_stale_feed_is_not_ok(store):
    store.save_timetable(parse_timetable({"trains": [timetable_item("1", "13:00", "13:01", ["wed"])]}))
    assert not store.feed_ok(NOON)
    store.set("board_at", NOON)
    assert store.feed_ok(NOON) and not store.feed_ok(NOON + 901)


def test_timing_is_learned_after_ten_live_samples(store):
    judged = {"error_s": -60, "sample_s": 240, "live": True, "unscheduled": False}
    for i in range(9):
        store.add_report(Report(NOON + i, "just_shut", "a", "a"), judged)
    assert store.timings() == (180, 120)
    store.add_report(Report(NOON + 9, "just_shut", "a", "a"), judged)
    assert store.timings() == (240, 120)
    assert store.accuracy(NOON + 10) == {"taps": 10, "close": 10}


def test_unscheduled_counts_days_not_reports(store):
    judged = {"error_s": None, "sample_s": None, "live": None, "unscheduled": True}
    for at in (NOON, NOON + 60, NOON + 86400):
        store.add_report(Report(at, "shut", "a", "a"), judged)
    assert store.unscheduled_by_hour(NOON + 90000) == {12: 2}


def halt(code, day, arr, dep, delay):
    return {"stationCode": code, "day": day, "scheduledArrival": arr, "scheduledDeparture": dep,
            "arrivalDelayMinutes": delay, "departureDelayMinutes": delay}


def test_history_of_a_passing_train_comes_from_the_stops_around_it():
    data = {"summary": {"punctualityPercentage": 25}, "route": [
        halt("A", 1, "22:00", "22:05", 90), halt("B", 1, "23:50", "23:55", 10), halt("C", 2, "00:30", "00:35", 20)]}
    assert parse_history(data, "BMO", 2, "00:10") == {"delay": 15, "on_time": 25}
    assert parse_history(data, "B", 1, "23:55")["delay"] == 10
    assert parse_history({"route": []}, "BMO", 1, "10:00") == {"delay": None, "on_time": None}


def test_half_the_past_average_is_added_until_enough_runs_are_seen(store):
    store.save_timetable(parse_timetable({"trains": [timetable_item("1", "13:00", "13:01", ["wed"])]}))
    store.save_history("1", {"delay": 30, "on_time": None}, NOON)
    (t,) = store.trains(NOON, NOON + 7200, NOON)
    assert t.usual_delay_min == 30 and t.dep == NOON + 3660 + 900


def test_forecasts_are_scored_against_the_real_departure(store):
    store.save_board(parse_board({"trains": [board_item("1", "2026-12-23T13:20:00+05:30", 20)]}), NOON)
    left = board_item("1", "2026-12-23T13:20:00+05:30", 20, "departed")
    left["live"]["departedAt"] = "2026-12-23T13:26:00+05:30"
    store.save_board(parse_board({"trains": [left]}), NOON + 5400)
    assert store.forecast_errors()["live"] == {"n": 1, "typical": 6, "within_10": 1}
    (day,) = store.past_days(NOON + 7200)
    assert day["seen"] == 1 and day["late"] == 20


def test_an_older_board_does_not_replace_a_newer_one(store):
    store.save_board(parse_board({"trains": [board_item("1", "2026-12-23T13:30:00+05:30", 30)]}), NOON)
    store.save_board(parse_board({"trains": [board_item("1", "2026-12-23T13:10:00+05:30", 10)]}), NOON - 600)
    assert store.trains(NOON, NOON + 7200, NOON)[0].delay_min == 30


def test_a_web_address_from_vercel_works(url):
    with connect(url + "&supa=base-pooler.x") as store:
        store.create_tables()
        store.create_tables()  # every new server does this
        assert store.get("n") == "0"


def test_tables_are_closed_to_the_public_web_api(store):
    rows = store.db.execute("SELECT relrowsecurity AS on FROM pg_class WHERE relkind = 'r' "
                            "AND relnamespace = current_schema()::regnamespace").fetchall()
    assert len(rows) == 9 and all(r["on"] for r in rows)
