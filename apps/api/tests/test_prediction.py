"""Pure-logic tests for the prediction engine — no database required."""

from datetime import datetime, timedelta, timezone

from gatesense.prediction.engine import (
    Window,
    merge_windows,
    predict_closure,
    window_to_out,
)

UTC = timezone.utc


def _win(gate, close, dur_s, p90_s, trains, names, conf):
    """Build a Window from a close time and P50/P90 durations."""
    return Window(
        gate_id=gate,
        predicted_close=close,
        predicted_open=close + timedelta(seconds=dur_s),
        p90_open=close + timedelta(seconds=p90_s),
        train_numbers=list(trains),
        train_names=list(names),
        confidence=conf,
        p50_duration_s=dur_s,
        p90_duration_s=p90_s,
    )


def test_predict_closure_math():
    base = datetime(2026, 7, 12, 14, 0, tzinfo=UTC)
    # cross = base + 0 delay + 180s run; t_close = cross - 180 lead = base.
    r = predict_closure(base, 0, 180, 300, 540, gate_lead_s=180)
    assert r["predicted_close"] == base
    assert r["predicted_open"] == base + timedelta(seconds=300)
    assert r["p90_open"] == base + timedelta(seconds=540)


def test_predict_closure_run_time_and_lead():
    base = datetime(2026, 7, 12, 14, 0, tzinfo=UTC)
    # cross = base + 300s; t_close = cross - 120 = base + 180s.
    r = predict_closure(base, 0, 300, 240, 480, gate_lead_s=120)
    assert r["predicted_close"] == base + timedelta(seconds=180)
    assert r["predicted_open"] == r["predicted_close"] + timedelta(seconds=240)
    assert r["p90_open"] == r["predicted_close"] + timedelta(seconds=480)


def test_predict_closure_delay_shifts_window():
    base = datetime(2026, 7, 12, 14, 0, tzinfo=UTC)
    on_time = predict_closure(base, 0, 180, 300, 540, gate_lead_s=180)
    late = predict_closure(base, 10, 180, 300, 540, gate_lead_s=180)
    shift = timedelta(minutes=10)
    assert late["predicted_close"] == on_time["predicted_close"] + shift
    assert late["predicted_open"] == on_time["predicted_open"] + shift
    assert late["p90_open"] == on_time["p90_open"] + shift


def test_merge_windows_collapses_back_to_back():
    t = datetime(2026, 7, 12, 17, 0, tzinfo=UTC)
    # Two 3-minute closures whose gate barely reopens: second closes 60s after the
    # first reopens (60s <= merge_gap_s of 120).
    w1 = _win("LC-250", t, 180, 300, ["47234"], ["MMTS BMO-MED"], "MEDIUM")
    c2 = w1.predicted_open + timedelta(seconds=60)  # t + 240s
    w2 = _win("LC-250", c2, 180, 300, ["12760"], ["EXP"], "HIGH")

    merged = merge_windows([w2, w1], merge_gap_s=120)  # unsorted input on purpose

    assert len(merged) == 1
    m = merged[0]
    assert m.predicted_close == t  # min of the two closes
    assert m.predicted_open == w2.predicted_open  # max of the two opens (t + 420s)
    assert m.p90_open == w2.p90_open  # max p90 (t + 540s)
    assert m.train_numbers == ["47234", "12760"]  # concatenated in close order
    assert m.train_names == ["MMTS BMO-MED", "EXP"]
    assert m.confidence == "MEDIUM"  # weakest of MEDIUM/HIGH
    # Durations recomputed from merged bounds, not carried over from either input.
    assert m.p50_duration_s == int((m.predicted_open - m.predicted_close).total_seconds()) == 420
    assert m.p90_duration_s == int((m.p90_open - m.predicted_close).total_seconds()) == 540


def test_merge_windows_keeps_distant_windows_separate():
    t = datetime(2026, 7, 12, 17, 0, tzinfo=UTC)
    w1 = _win("LC-250", t, 180, 300, ["A"], ["TrainA"], "MEDIUM")
    # Second closes 5 minutes after the first reopens — well beyond merge_gap_s.
    c2 = w1.predicted_open + timedelta(minutes=5)
    w2 = _win("LC-250", c2, 180, 300, ["B"], ["TrainB"], "MEDIUM")

    merged = merge_windows([w1, w2], merge_gap_s=120)

    assert len(merged) == 2
    assert [w.train_numbers for w in merged] == [["A"], ["B"]]


def test_merge_windows_empty():
    assert merge_windows([], merge_gap_s=120) == []


def test_window_to_out_duration_fields_coherent():
    t = datetime(2026, 7, 12, 17, 0, tzinfo=UTC)
    w1 = _win("LC-250", t, 180, 300, ["47234"], ["MMTS"], "MEDIUM")
    c2 = w1.predicted_open + timedelta(seconds=60)
    w2 = _win("LC-250", c2, 180, 300, ["12760"], ["EXP"], "HIGH")
    merged = merge_windows([w1, w2], merge_gap_s=120)

    out = window_to_out(merged[0])
    assert out.duration_s == int((out.predicted_open - out.predicted_close).total_seconds())
    assert out.p90_duration_s == int((out.p90_open - out.predicted_close).total_seconds())
    assert out.duration_s <= out.p90_duration_s
    assert out.merged_count == len(out.train_numbers) == 2
    assert out.confidence == "MEDIUM"
