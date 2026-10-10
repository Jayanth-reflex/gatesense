"""Pure-logic tests for the gate state machine precedence — no database."""

from datetime import datetime, timedelta, timezone

from gatesense.config import Settings
from gatesense.prediction.state_machine import decide_status
from gatesense.schemas import ClosureWindowOut

UTC = timezone.utc
NOW = datetime(2026, 7, 15, 12, 0, 0, tzinfo=UTC)
S = Settings()


def _window(close_offset_min, dur_s=300, conf="MEDIUM"):
    close = NOW + timedelta(minutes=close_offset_min)
    return ClosureWindowOut(
        gate_id="LC-250",
        predicted_close=close,
        predicted_open=close + timedelta(seconds=dur_s),
        p90_open=close + timedelta(seconds=dur_s + 120),
        duration_s=dur_s,
        p90_duration_s=dur_s + 120,
        train_numbers=["47101"],
        train_names=["MMTS"],
        confidence=conf,
    )


def _decide(**kw):
    defaults = dict(
        now=NOW,
        sensor_events=[],
        sensor_online=False,
        crowd_down_confirms=0,
        crowd_up_confirms=0,
        crowd_down_last_ts=None,
        crowd_up_last_ts=None,
        windows=[],
        settings=S,
    )
    defaults.update(kw)
    return decide_status(**defaults)


def test_fresh_sensor_down_beats_crowd_and_prediction():
    out = _decide(
        sensor_events=[(NOW - timedelta(seconds=30), "DOWN")],
        sensor_online=True,
        crowd_up_confirms=5,  # crowd says open
        windows=[_window(-2)],  # prediction: currently inside a closure too
    )
    assert out.state == "CLOSED"
    assert out.confidence == "HIGH"
    assert out.source == "sensor"


def test_stale_sensor_falls_through_to_crowd():
    out = _decide(
        sensor_events=[(NOW - timedelta(seconds=S.sensor_event_fresh_s + 60), "DOWN")],
        sensor_online=True,
        crowd_down_confirms=S.crowd_report_min_confirms,
        crowd_down_last_ts=NOW - timedelta(minutes=1),
    )
    assert out.state == "CLOSED"
    assert out.source == "crowd"
    assert out.confidence == "MEDIUM"


def test_offline_sensor_ignored_even_if_fresh_event():
    out = _decide(
        sensor_events=[(NOW - timedelta(seconds=10), "DOWN")],
        sensor_online=False,
        windows=[_window(30)],  # next closure in 30 min -> OPEN now
    )
    assert out.source == "prediction"
    assert out.state == "OPEN"


def test_crowd_below_threshold_falls_through_to_prediction():
    out = _decide(
        crowd_down_confirms=S.crowd_report_min_confirms - 1,
        windows=[_window(30)],
    )
    assert out.source == "prediction"
    assert out.state == "OPEN"


def test_inside_prediction_window_is_closed_with_window_confidence():
    out = _decide(windows=[_window(-2, conf="LOW")])  # closed 2 min ago, still within 5-min window
    assert out.state == "CLOSED"
    assert out.source == "prediction"
    assert out.confidence == "LOW"


def test_empty_everything_is_open_low_none():
    out = _decide()
    assert out.state == "OPEN"
    assert out.confidence == "LOW"
    assert out.source == "none"


def test_next_closure_is_first_not_yet_reopened():
    out = _decide(windows=[_window(30), _window(90), _window(-30)])
    # the -30 window already reopened; next should be the +30 one
    assert out.next_closure is not None
    assert out.next_closure.predicted_close == NOW + timedelta(minutes=30)


def test_newer_crowd_up_clears_an_older_crowd_down():
    # Both states confirmed inside the TTL: the gate reopened, so the later UP wins.
    out = _decide(
        crowd_down_confirms=3,
        crowd_up_confirms=2,
        crowd_down_last_ts=NOW - timedelta(minutes=8),
        crowd_up_last_ts=NOW - timedelta(minutes=1),
    )
    assert out.state == "OPEN"
    assert out.source == "crowd"
    assert out.last_confirmed_at == NOW - timedelta(minutes=1)


def test_newer_crowd_down_beats_older_crowd_up():
    out = _decide(
        crowd_down_confirms=2,
        crowd_up_confirms=2,
        crowd_down_last_ts=NOW - timedelta(minutes=1),
        crowd_up_last_ts=NOW - timedelta(minutes=8),
    )
    assert out.state == "CLOSED"
    assert out.last_confirmed_at == NOW - timedelta(minutes=1)


def test_unconfirmed_crowd_up_does_not_clear_confirmed_down():
    out = _decide(
        crowd_down_confirms=2,
        crowd_up_confirms=1,
        crowd_down_last_ts=NOW - timedelta(minutes=8),
        crowd_up_last_ts=NOW - timedelta(minutes=1),
    )
    assert out.state == "CLOSED"
