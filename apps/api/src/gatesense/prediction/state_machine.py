"""Gate status resolution: pure precedence core + DB-backed wrapper.

`decide_status` is the whole testable core and touches no database: it fuses the
three signal layers (live sensor > crowd reports > schedule prediction) into a
single answer with an honest confidence and source. `resolve_gate_status` is the
thin DB wrapper that gathers those signals for one gate and fills in the fields
only the caller knows (gate_id, as_of, the human-readable detail string).
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select

from gatesense.config import Settings, get_settings
from gatesense.models import GateEvent, SensorDevice
from gatesense.prediction.engine import build_upcoming_closures
from gatesense.schemas import ClosureWindowOut, GateStatusOut
from gatesense.services.crowd import crowd_signal

# LOW < MEDIUM < HIGH; "best" upcoming confidence is the strongest of the set.
_CONF_RANK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}
# gate_events written by ground-truth devices; 'crowd' rows are counted separately.
_SENSOR_SOURCES = ("esp32", "phone_cv", "sim")


def _ensure_aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _best(confidences: list[str]) -> str:
    return max(confidences, key=lambda c: _CONF_RANK.get(c, 0))


def decide_status(
    now: datetime,
    sensor_events: list[tuple[datetime, str]],
    sensor_online: bool,
    crowd_down_confirms: int,
    crowd_up_confirms: int,
    crowd_down_last_ts: datetime | None,
    crowd_up_last_ts: datetime | None,
    windows: list[ClosureWindowOut],
    settings: Settings,
) -> GateStatusOut:
    """Pure precedence resolver. ``gate_id``/``as_of``/``detail`` are placeholders
    the DB wrapper overwrites; every other field is authoritative here.

    Precedence: (1) fresh live sensor DOWN/UP, (2) crowd confirms over threshold,
    (3) schedule prediction; falling through to an honest OPEN/LOW/'none' default,
    because a level crossing is open the overwhelming majority of the time.
    """
    now = _ensure_aware(now)
    ordered = sorted(windows, key=lambda w: w.predicted_close)

    # next_closure = first window that has not fully reopened yet.
    next_closure = next(
        (w for w in ordered if _ensure_aware(w.predicted_open) > now), None
    )

    def out(**kw) -> GateStatusOut:
        kw.setdefault("sensor_online", sensor_online)
        kw.setdefault("next_closure", next_closure)
        return GateStatusOut(gate_id="", as_of=now, **kw)

    # (1) Live sensor — only authoritative while online AND recently confirmed.
    if sensor_online:
        du = [(ts, ev) for ts, ev in sensor_events if ev in ("DOWN", "UP")]
        if du:
            ts, ev = max(du, key=lambda pair: _ensure_aware(pair[0]))
            ts = _ensure_aware(ts)
            if (now - ts).total_seconds() <= settings.sensor_event_fresh_s:
                return out(
                    state="CLOSED" if ev == "DOWN" else "OPEN",
                    confidence="HIGH",
                    source="sensor",
                    last_confirmed_at=ts,
                )

    # (2) Crowd — when both states are confirmed the most recent report wins, so
    # a reopened gate clears. A tie goes to CLOSED: a false "open" costs more trust.
    down_ok = crowd_down_confirms >= settings.crowd_report_min_confirms
    up_ok = crowd_up_confirms >= settings.crowd_report_min_confirms
    if down_ok and up_ok:
        up_newer = crowd_up_last_ts is not None and (
            crowd_down_last_ts is None
            or _ensure_aware(crowd_up_last_ts) > _ensure_aware(crowd_down_last_ts)
        )
        down_ok, up_ok = not up_newer, up_newer
    if down_ok:
        return out(
            state="CLOSED", confidence="MEDIUM", source="crowd", last_confirmed_at=crowd_down_last_ts
        )
    if up_ok:
        return out(
            state="OPEN", confidence="MEDIUM", source="crowd", last_confirmed_at=crowd_up_last_ts
        )

    # (3) Prediction.
    if ordered:
        inside = next(
            (
                w
                for w in ordered
                if _ensure_aware(w.predicted_close) <= now <= _ensure_aware(w.predicted_open)
            ),
            None,
        )
        if inside is not None:
            return out(state="CLOSED", confidence=inside.confidence, source="prediction")
        upcoming = [w for w in ordered if _ensure_aware(w.predicted_open) > now]
        confidence = _best([w.confidence for w in upcoming]) if upcoming else "LOW"
        return out(state="OPEN", confidence=confidence, source="prediction")

    # No signal from any layer.
    return out(state="OPEN", confidence="LOW", source="none", next_closure=None)


def _detail(status: GateStatusOut, windows: list[ClosureWindowOut], now: datetime) -> str | None:
    """Human-readable one-liner; names the train numbers on a predicted closure."""
    if status.source == "prediction" and status.state == "CLOSED":
        inside = next(
            (
                w
                for w in windows
                if _ensure_aware(w.predicted_close) <= now <= _ensure_aware(w.predicted_open)
            ),
            None,
        )
        if inside is not None and inside.train_numbers:
            return f"Gate likely closed for train {', '.join(inside.train_numbers)}"
        return "Gate likely closed"
    if status.source == "sensor":
        return "Gate closed (live sensor)" if status.state == "CLOSED" else "Gate open (live sensor)"
    if status.source == "crowd":
        return (
            "Gate reported closed by nearby users"
            if status.state == "CLOSED"
            else "Gate reported open by nearby users"
        )
    nxt = status.next_closure
    if status.source == "prediction" and status.state == "OPEN" and nxt and nxt.train_numbers:
        return f"Open now; next closure expected for train {', '.join(nxt.train_numbers)}"
    return None


async def resolve_gate_status(session, gate_id: str, now: datetime) -> GateStatusOut:
    """Gather all three signal layers for ``gate_id`` and resolve the gate status.

    Safe on an empty database: every query returns nothing and the result is the
    honest OPEN/LOW/'none' default from ``decide_status``.
    """
    settings = get_settings()
    now = _ensure_aware(now)

    # Latest sensor DOWN/UP event (TRAIN_PASS is not a state transition).
    ev_row = (
        await session.execute(
            select(GateEvent.ts, GateEvent.event)
            .where(
                GateEvent.gate_id == gate_id,
                GateEvent.source.in_(_SENSOR_SOURCES),
                GateEvent.event.in_(("DOWN", "UP")),
            )
            .order_by(GateEvent.ts.desc())
            .limit(1)
        )
    ).first()
    sensor_events = [(ev_row.ts, ev_row.event)] if ev_row is not None else []

    # Sensor online = the freshest device heartbeat for this gate is recent.
    last_seen = (
        await session.execute(
            select(func.max(SensorDevice.last_seen)).where(SensorDevice.gate_id == gate_id)
        )
    ).scalar_one_or_none()
    sensor_online = (
        last_seen is not None
        and (now - _ensure_aware(last_seen)).total_seconds() <= settings.sensor_stale_s
    )

    crowd = await crowd_signal(session, gate_id, now, settings)

    windows = await build_upcoming_closures(
        session, gate_id, now, horizon_hours=settings.poll_window_hours
    )

    status = decide_status(
        now,
        sensor_events,
        sensor_online,
        crowd.down_confirms,
        crowd.up_confirms,
        crowd.down_last_ts,
        crowd.up_last_ts,
        windows,
        settings,
    )
    status.gate_id = gate_id
    status.as_of = now
    status.detail = _detail(status, windows, now)
    return status
