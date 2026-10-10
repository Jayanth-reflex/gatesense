"""Historical closure-pattern bands read from the pattern-mining output.

Answers "what is the usual pattern?" — the per-hour P50/P90 closure durations and
closures-per-hour a user sees as "between 17:00 and 18:00 the gate typically
closes 4 times, ~5 min each, up to 9 min". Pure read-through of ``closure_stats``.
"""

from __future__ import annotations

from sqlalchemy import select

from gatesense.models import ClosureStat
from gatesense.schemas import PatternOut


async def usual_pattern(
    session, gate_id: str, hour: int | None = None, dow: int | None = None
) -> list[PatternOut]:
    """Return mined closure bands for ``gate_id``, optionally filtered to a given
    hour and/or day-of-week, ordered by hour. Empty ``closure_stats`` -> ``[]``."""
    stmt = select(ClosureStat).where(ClosureStat.gate_id == gate_id)
    if hour is not None:
        stmt = stmt.where(ClosureStat.hour == hour)
    if dow is not None:
        stmt = stmt.where(ClosureStat.dow == dow)
    stmt = stmt.order_by(ClosureStat.hour)

    rows = (await session.execute(stmt)).scalars().all()
    return [
        PatternOut(
            gate_id=r.gate_id,
            hour=r.hour,
            dow=r.dow,
            closures_per_hour=r.closures_per_hour,
            p50_duration_s=r.p50_duration_s,
            p90_duration_s=r.p90_duration_s,
            sample_n=r.sample_n,
            train_type=r.train_type,
        )
        for r in rows
    ]
