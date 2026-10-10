"""Pure-logic tests for pattern mining: pairing and clustering — no database."""

from datetime import datetime, timedelta, timezone

from gatesense.jobs.pattern_mining import _p, cluster_minutes, pair_closures

UTC = timezone.utc
T0 = datetime(2026, 7, 15, 3, 0, 0, tzinfo=UTC)


def _ev(offset_s, event):
    return (T0 + timedelta(seconds=offset_s), event)


def test_pair_simple_down_up():
    closures = pair_closures([_ev(0, "DOWN"), _ev(300, "UP")])
    assert len(closures) == 1
    assert closures[0].duration_s == 300


def test_duplicate_down_first_wins():
    # DOWN, DOWN, UP -> one closure measured from the FIRST down
    closures = pair_closures([_ev(0, "DOWN"), _ev(60, "DOWN"), _ev(300, "UP")])
    assert len(closures) == 1
    assert closures[0].down_ts == T0
    assert closures[0].duration_s == 300


def test_up_without_down_dropped():
    closures = pair_closures([_ev(0, "UP"), _ev(100, "DOWN"), _ev(400, "UP")])
    assert len(closures) == 1
    assert closures[0].down_ts == T0 + timedelta(seconds=100)


def test_train_pass_attached_between_down_and_up():
    closures = pair_closures([_ev(0, "DOWN"), _ev(120, "TRAIN_PASS"), _ev(300, "UP")])
    assert closures[0].train_pass_ts == T0 + timedelta(seconds=120)


def test_junk_intervals_discarded():
    # too short (<20s) and too long (>45min) are dropped
    closures = pair_closures(
        [_ev(0, "DOWN"), _ev(5, "UP"), _ev(100, "DOWN"), _ev(100 + 46 * 60, "UP")]
    )
    assert closures == []


def test_cluster_splits_on_large_gap():
    # two tight groups around 02:40 and 13:40, far apart
    minutes = [160, 162, 165, 820, 822, 825]
    clusters = cluster_minutes(minutes, gap_min=45)
    assert len(clusters) == 2
    assert clusters[0] == [160, 162, 165]
    assert clusters[1] == [820, 822, 825]


def test_cluster_merges_within_gap():
    clusters = cluster_minutes([100, 130, 160, 190], gap_min=45)
    assert len(clusters) == 1


def test_percentile_interpolation():
    vals = [100.0, 200.0, 300.0, 400.0, 500.0]
    assert _p(vals, 0.5) == 300
    assert _p(vals, 0.9) == 460
    assert _p([], 0.5) == 0
    assert _p([250.0], 0.9) == 250
