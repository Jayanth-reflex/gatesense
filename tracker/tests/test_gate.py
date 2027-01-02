from tracker import gate
from tracker.gate import Habit, Report, Train, chance_shut, expect, forecast, judge, status

T = 1_800_000_000


def train(at, live=True, number="1", halt=60):
    return Train(number, "Train " + number, at, at, at + halt, live)


def rep(ago, kind, who="a"):
    return Report(T - ago, kind, who, who)


def test_no_data_is_never_open():
    assert status(T, [], [], feed_ok=False)["state"] == "not_sure"
    assert status(T, [], [], feed_ok=True)["state"] == "no_train_due"


def test_train_times_alone_never_say_open():
    closures = forecast([train(T + 600)])
    states = {status(T + s, [], closures, ok)["state"] for s in range(-3600, 3600, 30) for ok in (True, False)}
    assert states == {"likely_shut", "no_train_due", "not_sure"}


def test_one_shut_report_is_enough_but_open_needs_two_people():
    assert status(T, [rep(60, "shut")], [], True)["state"] == "shut"
    assert status(T, [rep(60, "open")], [], True)["state"] == "no_train_due"
    assert status(T, [rep(90, "open"), rep(60, "open", "b")], [], True)["state"] == "open"
    same_address = [Report(T - 90, "open", "a", "x"), Report(T - 60, "open", "b", "x")]
    assert status(T, same_address, [], True)["state"] == "no_train_due"


def test_newest_report_wins_and_old_ones_expire():
    assert status(T, [rep(120, "open"), rep(90, "open", "b"), rep(30, "shut", "c")], [], True)["state"] == "shut"
    assert status(T, [rep(601, "shut")], [], True)["state"] == "no_train_due"


def test_open_reports_do_not_survive_a_new_closure():
    opens = [rep(120, "open"), rep(100, "open", "b")]
    started_after = forecast([train(T + 170)])  # window began 10 s ago
    assert status(T, opens, started_after, True)["state"] == "likely_shut"
    started_before = forecast([train(T + 30)])  # window began 150 s ago, people still say open
    assert status(T, opens, started_before, True)["state"] == "open"


def test_close_trains_become_one_closure():
    joined = forecast([train(T), train(T + 400, live=False, number="2")])
    assert len(joined) == 1
    assert (joined[0].shut, joined[0].open, joined[0].live) == (T - 180, T + 520, False)
    assert len(forecast([train(T), train(T + 1200, number="2")])) == 2


def test_reports_are_scored_against_the_forecast():
    closures = forecast([train(T)])
    r = judge(T - 240, "just_shut", closures)
    assert (r["error_s"], r["number"], r["sched"], r["unscheduled"]) == (-60, "1", T, False)
    assert judge(T + 140, "just_opened", closures)["error_s"] == 20
    assert judge(T + 5000, "shut", closures)["unscheduled"]
    assert not judge(T + 5000, "open", closures)["unscheduled"]


def test_usual_day_counts_minutes_and_finds_clear_times():
    hour = 3600
    day = gate.usual_day([gate.Closure(9 * hour + 3300, 10 * hour + 300, False)], 0)
    assert day["closures"] == 1 and day["minutes"][59] == 5 and day["minutes"][60] == 5
    assert day["gaps"] == [{"from": 6 * hour, "to": 9 * hour + 3300}, {"from": 10 * hour + 300, "to": 22 * hour}]


def test_a_northbound_train_is_off_the_gate_when_it_arrives():
    t = train(T, halt=300)
    assert forecast([t])[0].open == T + 360
    t.south = False
    assert forecast([t])[0].open == T + 60


def run(minutes, live=True, delay=0, here=False):
    return {"arr": T + minutes * 60, "dep": T + minutes * 60 + 60, "updated": T, "live": live, "delay_min": delay,
            "here": here}


def test_a_train_on_its_way_loses_the_time_it_usually_loses():
    habit = Habit([[180, 0], [60, 10], [0, 30]], 30, 120)
    assert expect(run(120), habit) == (T + 145 * 60, T + 147 * 60)  # on average 5 late at that point, 30 at Bolarum
    assert expect(run(30), habit)[0] == T + 35 * 60  # 10 more on average, counted half this close in
    assert expect(run(-1), habit)[0] == T + 120  # not here yet, so not in the past
    assert expect(run(-1, here=True), habit) == (T - 60, T)


def test_a_train_not_started_needs_its_whole_journey():
    habit = Habit([[45, 0], [0, 10]], 10)
    assert expect(run(20, live=False), habit)[0] == T + 45 * 60
    assert expect(run(60, live=False), habit)[0] == T + 70 * 60
    assert expect(run(60, live=False, delay=25), habit)[0] == T + 60 * 60


def test_chance_is_certain_for_a_train_that_is_here_and_spread_out_for_one_far_away():
    t = train(T)
    t.here = True
    assert chance_shut(T, T, [t]) == 1 and chance_shut(T + 600, T, [t]) == 0
    far = train(T + 5400)
    assert 0 < chance_shut(T + 5400, T, [far]) < 0.5
    assert chance_shut(T + 5400, T, [far, far]) > chance_shut(T + 5400, T, [far])
    assert chance_shut(T, T, []) == 0


def test_open_reports_end_when_the_next_train_of_a_joined_closure_comes():
    closures = forecast([train(T - 300), train(T + 60, number="2")])
    assert len(closures) == 1
    opens = [rep(200, "open"), rep(190, "open", "b")]
    assert status(T - 125, opens, closures, True)["state"] == "open"
    assert status(T, opens, closures, True)["state"] == "likely_shut"
