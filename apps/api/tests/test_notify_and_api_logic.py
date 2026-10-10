"""Pure-logic tests for notification dedup keys, quiet hours, client-IP trust and
the public Telegram handle — no database or network."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.dialects.postgresql import Range

from gatesense.api import deps
from gatesense.api.routers.meta import _telegram_handle
from gatesense.api.routers.subscribe import _quiet_hours
from gatesense.notify.dispatcher import closure_keys, in_quiet_hours
from gatesense.schemas import ClosureWindowOut, SubscribeIn
from gatesense.services.events import device_may_report

IST = ZoneInfo("Asia/Kolkata")
T0 = datetime(2026, 7, 15, 9, 0, tzinfo=timezone.utc)  # 14:30 IST


def _window(close, trains):
    return ClosureWindowOut(
        gate_id="LC-250",
        predicted_close=close,
        predicted_open=close + timedelta(minutes=5),
        duration_s=300,
        train_numbers=trains,
        confidence="MEDIUM",
    )


# ---------------------------------------------------------------- dedup keys
def test_key_survives_predicted_time_drifting_across_a_bucket():
    # Same closure, re-predicted 4 minutes later after a delay update.
    before = closure_keys(_window(T0 + timedelta(minutes=4), ["47101"]), IST)
    after = closure_keys(_window(T0 + timedelta(minutes=8), ["47101"]), IST)
    assert before == after


def test_distinct_closures_close_together_get_distinct_keys():
    a = closure_keys(_window(T0, ["47101"]), IST)
    b = closure_keys(_window(T0 + timedelta(minutes=3), ["17063"]), IST)
    assert set(a).isdisjoint(b)


def test_merged_window_leads_with_first_train_and_covers_the_rest():
    keys = closure_keys(_window(T0, ["47101", "17063"]), IST)
    assert keys[0] == closure_keys(_window(T0, ["47101"]), IST)[0]
    assert len(keys) == 2


def test_key_uses_local_date_not_utc_date():
    # 19:00 UTC on the 15th is 00:30 IST on the 16th.
    late = datetime(2026, 7, 15, 19, 0, tzinfo=timezone.utc)
    assert closure_keys(_window(late, ["47120"]), IST) == ["LC-250:2026-07-16:47120"]


def test_window_without_trains_falls_back_to_time_bucket():
    assert closure_keys(_window(T0, []), IST) == closure_keys(
        _window(T0 + timedelta(minutes=2), []), IST
    )


# ---------------------------------------------------------------- quiet hours
def _sub(start, end):
    body = SubscribeIn(
        channel="telegram",
        gate_id="LC-250",
        telegram_chat_id="1",
        quiet_hours_start=start,
        quiet_hours_end=end,
    )
    return SimpleNamespace(quiet_hours=_quiet_hours(body))


def test_overnight_quiet_hours_are_stored_as_a_valid_range_and_honoured():
    sub = _sub(22, 6)
    assert sub.quiet_hours.lower < sub.quiet_hours.upper  # Postgres would reject otherwise
    assert {h for h in range(24) if in_quiet_hours(sub, h)} == {22, 23, 0, 1, 2, 3, 4, 5}


def test_same_day_quiet_hours():
    sub = _sub(13, 15)
    assert [h for h in range(24) if in_quiet_hours(sub, h)] == [13, 14]


def test_no_quiet_hours_when_unset_or_empty():
    assert not in_quiet_hours(_sub(None, None), 3)
    assert _sub(7, 7).quiet_hours is None
    assert not in_quiet_hours(SimpleNamespace(quiet_hours=Range(9, 9, bounds="[)")), 9)


# ---------------------------------------------------------------- client ip
def _request(xff, peer="10.0.0.9"):
    headers = {"x-forwarded-for": xff} if xff else {}
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=peer))


@pytest.mark.parametrize(
    ("hops", "xff", "expected"),
    [
        (0, "1.2.3.4", "10.0.0.9"),  # header ignored unless a proxy is trusted
        (1, "6.6.6.6, 1.2.3.4", "1.2.3.4"),  # client-forged left entry is skipped
        (2, "6.6.6.6, 1.2.3.4, 172.16.0.1", "1.2.3.4"),
        (1, None, "10.0.0.9"),
        (2, "1.2.3.4", "10.0.0.9"),  # fewer hops than configured: fall back to peer
    ],
)
def test_client_ip_only_trusts_configured_proxy_hops(monkeypatch, hops, xff, expected):
    monkeypatch.setattr(deps, "get_settings", lambda: SimpleNamespace(trusted_proxy_hops=hops))
    assert deps.client_ip(_request(xff)) == expected


# ---------------------------------------------------------------- misc
def test_telegram_handle_prefers_bot_and_rejects_numeric_chat_ids():
    cfg = lambda bot, channel: SimpleNamespace(telegram_bot_username=bot, telegram_channel=channel)  # noqa: E731
    assert _telegram_handle(cfg("@GateSenseBot", "@bolarum_gate")) == "GateSenseBot"
    assert _telegram_handle(cfg(None, "@bolarum_gate")) == "bolarum_gate"
    assert _telegram_handle(cfg(None, "-1001234567890")) is None
    assert _telegram_handle(cfg(None, None)) is None


def test_device_may_only_report_its_own_gate():
    device = SimpleNamespace(gate_id="LC-250")
    assert device_may_report(device, "LC-250")
    assert not device_may_report(device, "LC-249")
    assert device_may_report(SimpleNamespace(gate_id=None), "LC-249")
