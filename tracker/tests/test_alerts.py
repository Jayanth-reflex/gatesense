from tracker.alerts import allowed_endpoint, due
from tracker.gate import Report, Train, forecast

T = 1_800_000_000
SUB = {"lang": "en", "days": "0123456", "from_min": 0, "to_min": 1440, "alerted": "", "waiting_since": None}


def train(number, at):
    return Train(number, "Train " + number, at, at, at + 60, True)


def test_one_alert_per_closure_even_when_a_train_joins_it():
    closures = forecast([train("1", T + 700)])
    ((_, column, value),) = due(SUB, T, closures, [])
    assert column == "alerted"
    joined = forecast([train("1", T + 700), train("2", T + 900)])
    assert due(SUB | {"alerted": value}, T, joined, []) == []


def test_no_alert_outside_chosen_hours():
    closures = forecast([train("1", T + 700)])
    assert due(SUB | {"days": ""}, T, closures, []) == []


def test_reopening_alert():
    waiting = SUB | {"days": "", "waiting_since": T - 100}
    closures = forecast([train("1", T + 30)])
    assert due(waiting, T, closures, []) == []
    assert due(waiting, T, closures, [Report(T - 10, "just_opened", "a", "a")])[0][0]["title"] == "Gate reported open"
    assert due(waiting, T + 300, closures, [])[0][0]["title"] == "Gate should be open now"


def test_only_push_services_are_accepted():
    assert allowed_endpoint("https://fcm.googleapis.com/fcm/send/x")
    assert allowed_endpoint("https://updates.push.services.mozilla.com/wpush/v2/x")
    for bad in ("http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://fcm.googleapis.com.evil.test/x"):
        assert not allowed_endpoint(bad)
