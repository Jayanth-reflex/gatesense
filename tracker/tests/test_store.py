from datetime import datetime

import pytest

from tracker.feed import IST, parse_board, parse_history, parse_past_run, parse_timetable
from tracker.gate import Report
from tracker.record import patterns
from tracker.store import SCHEMA, connect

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
        store.save_board(parse_board({"trains": [board_item("1", f"2026-12-{d}T13:16:00+05:30", 15)]}), NOON - (23 - d) * 86400)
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


def test_timing_is_learned_from_the_real_times_of_trains(store):
    store.save_timetable(parse_timetable({"trains": [timetable_item("1", "13:00", "13:01", ["wed"])]}))
    judged = {"error_s": -60, "number": "1", "sched": NOON + 3660, "live": True, "unscheduled": False}
    now = NOON + 30 * 3600
    for i in range(6):
        store.add_report(Report(NOON + i, "just_shut", "a", "a"), judged | {"sched": NOON + i * 86400})
        (due,) = store.reports_due(now)
        assert due["number"] == "1" and store.timings() == (180 if i < 5 else 210, 60)
        store.check_report(due["id"], (NOON + i + 240, NOON + i + 300) if i < 5 else (NOON + 9000, NOON + 9060))
    assert store.reports_due(now) == []
    assert store.timings() == (210, 60)  # five guesses of 180 and five reports of 240. The sixth was not that train
    assert store.accuracy(NOON + 10) == {"taps": 6, "close": 6}


def test_a_report_of_opening_is_timed_from_when_the_train_is_off_the_gate(store):
    store.save_timetable(parse_timetable({"trains": [timetable_item("1", "13:00", "13:01", ["wed"])]}))
    judged = {"error_s": 0, "number": "1", "sched": NOON + 3660, "live": True, "unscheduled": False}
    for south, sample in ((False, 120), (True, 20)):
        store.save_history("1", {"delay": 0, "on_time": None, "past": [[60, 0]], "south": south}, NOON)
        store.add_report(Report(NOON + 3720, "just_opened", "a", "a"), judged)
        store.check_report(store.reports_due(NOON + 30 * 3600)[0]["id"], (NOON + 3600, NOON + 3700))
        assert store.db.execute("SELECT sample_s FROM reports ORDER BY id DESC").fetchone()["sample_s"] == sample


def test_many_reports_of_one_train_count_once(store):
    store.save_timetable(parse_timetable({"trains": [timetable_item("1", "13:00", "13:01", ["wed"])]}))
    judged = {"error_s": 0, "number": "1", "sched": NOON, "live": True, "unscheduled": False}
    for i in range(12):
        store.add_report(Report(NOON + i, "just_shut", "a", "a"), judged)
    for r in store.reports_due(NOON + 30 * 3600):
        store.check_report(r["id"], (NOON - 600, NOON - 540))
    assert store.timings() == (180, 60)


def test_a_southbound_train_at_the_station_still_has_to_cross(store):
    item = board_item("1", "2026-12-23T12:00:00+05:30", 0, "at-station")
    store.save_board(parse_board({"trains": [item]}), NOON + 120)
    store.set("board_at", NOON + 120)
    (t,) = store.trains(NOON, NOON + 7200, NOON + 120)
    assert t.here and t.off_gate == NOON + 240


def test_a_train_that_left_the_board_does_not_come_back_later(store):
    store.save_history("1", {"delay": 60, "on_time": None, "past": [[60, 60], [0, 60]], "south": True}, NOON)
    store.save_timetable(parse_timetable({"trains": [timetable_item("1", "12:10", "12:11", ["wed"])]}))
    store.save_board(parse_board({"trains": [board_item("1", "2026-12-23T12:11:00+05:30", 0, "not-started")]}), NOON)
    store.set("board_at", NOON + 1200)
    assert store.trains(NOON + 1200, NOON + 7200, NOON + 1200) == []


def test_a_fresh_board_decides_which_timetable_trains_run(store):
    store.save_timetable(parse_timetable({"trains": [
        timetable_item("1", "13:00", "13:01", ["wed"]), timetable_item("2", "19:50", "19:51", ["wed"])]}))
    store.set("board_at", NOON)
    assert [t.number for t in store.trains(NOON, NOON + 30000, NOON)] == ["2"]  # beyond what the board lists
    assert [t.number for t in store.trains(NOON, NOON + 30000, NOON + 901)] == ["1", "2"]  # an old board decides nothing


def test_a_freak_average_stays_out_after_live_sightings(store):
    store.save_timetable(parse_timetable({"trains": [timetable_item("1", "13:00", "13:01", ["wed"])]}))
    store.save_history("1", {"delay": 316, "on_time": None, "past": [[60, 300], [0, 316]], "south": True}, NOON)
    for d in range(18, 23):
        store.save_board(parse_board({"trains": [board_item("1", f"2026-12-{d}T13:11:00+05:30", 10)]}), NOON - (23 - d) * 86400)
    (t,) = store.trains(NOON, NOON + 7200, NOON)
    assert t.usual_delay_min == 10 and t.arr == NOON + 4200


def test_one_odd_train_does_not_lose_the_board_and_an_empty_timetable_is_refused():
    good = board_item("1", "2026-12-23T13:00:00+05:30")
    assert len(parse_board({"trains": [{"train": {"number": "2"}, "live": None}, good]})) == 1
    with pytest.raises(ValueError):
        parse_timetable({"trains": []})


def test_unscheduled_counts_days_not_reports(store):
    judged = {"error_s": None, "number": None, "sched": None, "live": None, "unscheduled": True}
    for at in (NOON, NOON + 60, NOON + 86400):
        store.add_report(Report(at, "shut", "a", "a"), judged)
    assert store.unscheduled_by_hour(NOON + 90000) == {12: 2}


def halt(code, day, arr, dep, delay):
    return {"stationCode": code, "day": day, "scheduledArrival": arr, "scheduledDeparture": dep,
            "arrivalDelayMinutes": delay, "departureDelayMinutes": delay}


def test_history_of_a_passing_train_comes_from_the_stops_around_it():
    data = {"summary": {"punctualityPercentage": 25}, "route": [
        halt("A", 1, "22:00", "22:05", 90), halt("B", 1, "23:50", "23:55", 10), halt("C", 2, "00:30", "00:35", 20),
        halt("D", 2, "01:00", "01:05", None)]}
    h = parse_history(data, "BMO", 2, "00:10")
    assert (h["delay"], h["on_time"], h["south"]) == (15, 25, None)
    assert h["past"] == [[125, 90], [20, 10], [0, 15]]
    assert parse_history(data, "B", 1, "23:55")["delay"] == 10
    assert parse_history({"route": []}, "BMO", 1, "10:00") == {
        "delay": None, "on_time": None, "past": [], "south": None}


def test_direction_comes_from_the_stops_next_to_bolarum():
    a, b = halt("GDPL", 1, "09:50", "09:51", 0), halt("BOZ", 1, "10:05", "10:06", 0)
    assert parse_history({"route": [a, b]}, "BMO", 1, "10:00")["south"] is True
    a, b = halt("BOZ", 1, "09:50", "09:51", 0), halt("GDPL", 1, "10:05", "10:06", 0)
    assert parse_history({"route": [a, b]}, "BMO", 1, "10:00")["south"] is False


def test_the_past_average_is_added_without_live_data(store):
    store.save_timetable(parse_timetable({"trains": [timetable_item("1", "13:00", "13:01", ["wed"])]}))
    store.save_history("1", {"delay": 30, "on_time": None}, NOON)
    (t,) = store.trains(NOON, NOON + 7200, NOON)
    assert t.usual_delay_min == 30 and t.dep == NOON + 3660 + 1800


def test_databases_made_before_the_new_columns_get_them(url):
    with connect(url) as store:
        store.db.execute(SCHEMA)
        store.db.execute("INSERT INTO history VALUES ('1', 30, 40, 1)")
        store.create_tables()
        store.create_tables()
        store.save_history("1", {"delay": 20, "on_time": None, "past": [[60, 0]], "south": False}, NOON)
        assert store.db.execute("SELECT past FROM history").fetchone()["past"] == [[60, 0]]
        store.save_history("1", {"delay": None, "on_time": None, "past": [], "south": None}, NOON)
        assert store.db.execute("SELECT south FROM history").fetchone()["south"] is False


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
    assert len(rows) == 11 and all(r["on"] for r in rows)


def test_a_past_run_of_a_passing_train_uses_the_stops_around_it():
    data = {"status": "completed", "route": [
        {"stationCode": "A", "delayDeparture": 10}, {"stationCode": "X"}, {"stationCode": "BMO"},
        {"stationCode": "B", "delayArrival": 20, "delayDeparture": 21}]}
    r = parse_past_run(data, "BMO")
    assert (r["delay_min"], r["arr"], r["cancelled"]) == (15, None, False)
    assert r["stops"] == [["A", None, 10], ["B", 20, 21]]
    data["route"][2] |= {"actualArrival": "2026-12-23T13:00:00+05:30", "delayArrival": 0}
    r = parse_past_run(data, "BMO")
    assert (r["delay_min"], r["arr"], r["dep"]) == (0, NOON + 3600, None)
    data["route"][2]["actualDeparture"] = "2026-12-23T13:02:00+05:30"
    assert parse_past_run(data, "BMO")["dep"] == NOON + 3720
    assert parse_past_run({"route": []}, "BMO")["delay_min"] is None


def past(number, day, late):
    return {"number": number, "sched": NOON + day * 86400, "delay_min": late}


def test_each_train_is_compared_with_its_own_normal():
    # Train 1 is always an hour late. Train 2 is late only on day 0, a Wednesday, and day 2, Christmas.
    runs = [past("1", d, 60) for d in range(5)] + [past("2", d, 30 if d in (0, 2) else 0) for d in range(5)]
    p = patterns(runs + [past("3", 0, 90), past("4", 0, 90)], {"2026-12-23": 9.0, "2026-12-24": 0.0}, {"3": 10})
    assert [(g["n"], g["late"]) for g in p["weekday"]] == [(0, 0), (0, 0), (3, 2), (2, 0), (2, 1), (2, 0), (2, 0)]
    assert (p["holiday"]["n"], p["holiday"]["late"]) == (4, 1)  # 25 and 26 December. Train 4 has no normal
    assert (p["rain"]["n"], p["dry"]["n"]) == (3, 2)
    assert not any(g["clear"] for g in p["weekday"])


def test_a_weekday_is_called_worse_only_if_its_days_agree():
    normal = [past(str(n), d, 0) for n in range(10) for d in range(56) if d % 7]
    steady = [past(str(n), d, 60 if n < 6 + d // 28 else 0) for n in range(10) for d in range(0, 56, 7)]
    one_bad_day = [past(str(n), d, 60 if d == 49 else 0) for n in range(10) for d in range(0, 56, 7)]
    assert patterns(normal + steady, {}, {})["weekday"][2]["clear"] == 1
    p = patterns(normal + one_bad_day, {}, {})
    assert p["weekday"][2]["late"] == 10 and p["weekday"][2]["clear"] == 0
    assert [(d["late"], d["n"]) for d in p["days"] if d["late"]] == [(10, 10)]


def test_weather_is_asked_for_only_where_it_is_missing(store):
    assert store.first_day_without_weather() is None
    for d in range(2):
        store.save_past_run(past("1", d, 5) | {"started": str(d), "cancelled": False})
    store.save_days([{"day": "2026-12-23", "weather_code": 61, "rain_mm": 4.0}])
    assert store.first_day_without_weather() == "2026-12-24"
    assert store.patterns()["weekday"][2]["n"] == 0  # one train with too few runs and no average
