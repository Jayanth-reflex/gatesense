"""Idempotent seed of the corridor reference data.

Usage:
    python -m gatesense.ingest.seed --source samples
    python -m gatesense.ingest.seed --source /path/to/datagov_timetable.csv

Every table is written with PostgreSQL ``INSERT ... ON CONFLICT DO UPDATE`` so a
second run with the same inputs changes nothing (identical summary counts).
Stations always come from the committed GeoJSON subset — a data.gov.in CSV has
no coordinates, and the corridor station set is fixed — which also guarantees
the schedule/gate foreign keys resolve.
"""

from __future__ import annotations

import argparse
import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.config import get_settings
from gatesense.db import dispose_engine, get_sessionmaker
from gatesense.ingest.parse_stations import StationRow, parse_stations_geojson
from gatesense.ingest.parse_timetable import (
    ScheduleRow,
    TrainRow,
    parse_datagov_csv,
    parse_sample_csvs,
)
from gatesense.models import Gate, GateTrainTiming, Schedule, Station, Train

# Approximate position of the level crossing itself, a few metres from the BMO
# platform on the road side.
LC250_LAT = 17.5415
LC250_LON = 78.4875


def _find_sample_dir() -> Path:
    """Locate data/samples. GATESENSE_SAMPLES_DIR wins (used in the Docker image
    where the repo tree isn't present); otherwise walk up to the repo root."""
    env_dir = os.environ.get("GATESENSE_SAMPLES_DIR")
    if env_dir:
        return Path(env_dir)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "data" / "samples"
        if (candidate / "bmo_corridor_trains.csv").exists():
            return candidate
    # Fallback: repo_root == parents[5] (ingest/gatesense/src/api/apps/root).
    return here.parents[5] / "data" / "samples"


def _load_dataset(
    source: str,
) -> tuple[list[TrainRow], list[ScheduleRow], list[StationRow]]:
    sample_dir = _find_sample_dir()
    stations = parse_stations_geojson(sample_dir / "stations_bmo_subset.geojson")

    if source == "samples":
        trains, schedules = parse_sample_csvs(
            sample_dir / "bmo_corridor_trains.csv",
            sample_dir / "bmo_corridor_schedules.csv",
        )
    else:
        path = Path(source)
        if not path.exists():
            raise FileNotFoundError(f"--source path not found: {source}")
        trains, schedules = parse_datagov_csv(path)

    return trains, schedules, stations


def _minutes(row: ScheduleRow) -> int | None:
    t = row.dep or row.arr
    if t is None:
        return None
    return row.day_offset * 1440 + t.hour * 60 + t.minute


def compute_prev_stations(
    schedules: list[ScheduleRow], gate_station: str
) -> dict[str, str]:
    """For every train that stops/passes at the gate station, the code of the
    adjacent station it comes from — the station immediately before the gate in
    time order (BOZ for down-line, GDPL for up-line in the samples)."""
    by_train: dict[str, list[ScheduleRow]] = {}
    for r in schedules:
        by_train.setdefault(r.train_number, []).append(r)

    prev: dict[str, str] = {}
    for tn, rows in by_train.items():
        gate_rows = [r for r in rows if r.station_code == gate_station]
        if not gate_rows:
            continue
        gate_m = _minutes(gate_rows[0])
        others = [r for r in rows if r.station_code != gate_station]
        if not others:
            continue
        if gate_m is not None:
            before = [r for r in others if (_minutes(r) is not None and _minutes(r) < gate_m)]
            if before:
                prev[tn] = max(before, key=lambda r: _minutes(r)).station_code
                continue
        # No station strictly precedes the gate → nearest neighbour by time.
        timed = [r for r in others if _minutes(r) is not None]
        chosen = min(timed, key=lambda r: _minutes(r)) if timed else others[0]
        prev[tn] = chosen.station_code

    return prev


async def _upsert_stations(session: AsyncSession, rows: list[StationRow]) -> None:
    if not rows:
        return
    values = [
        {"code": r.code, "name": r.name, "lat": r.lat, "lon": r.lon, "zone": r.zone}
        for r in rows
    ]
    stmt = pg_insert(Station).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=[Station.code],
        set_={
            "name": stmt.excluded.name,
            "lat": stmt.excluded.lat,
            "lon": stmt.excluded.lon,
            "zone": stmt.excluded.zone,
        },
    )
    await session.execute(stmt)


async def _upsert_trains(session: AsyncSession, rows: list[TrainRow]) -> None:
    if not rows:
        return
    # Dedupe by number so a single statement never touches a conflict row twice.
    dedup: dict[str, TrainRow] = {r.number: r for r in rows}
    values = [{"number": r.number, "name": r.name, "type": r.type} for r in dedup.values()]
    stmt = pg_insert(Train).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=[Train.number],
        set_={"name": stmt.excluded.name, "type": stmt.excluded.type},
    )
    await session.execute(stmt)


async def _upsert_schedules(session: AsyncSession, rows: list[ScheduleRow]) -> None:
    if not rows:
        return
    # The unique key is (station_code, train_number); collapse duplicates so the
    # ON CONFLICT statement is well-formed.
    dedup: dict[tuple[str, str], ScheduleRow] = {}
    for r in rows:
        dedup[(r.station_code, r.train_number)] = r
    values = [
        {
            "train_number": r.train_number,
            "station_code": r.station_code,
            "arr": r.arr,
            "dep": r.dep,
            "day_offset": r.day_offset,
            "distance_km": r.distance_km,
            "halts": r.halts,
            "days_of_week": r.days_of_week,
        }
        for r in dedup.values()
    ]
    stmt = pg_insert(Schedule).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["station_code", "train_number"],  # ix_schedules_station_train
        set_={
            "arr": stmt.excluded.arr,
            "dep": stmt.excluded.dep,
            "day_offset": stmt.excluded.day_offset,
            "distance_km": stmt.excluded.distance_km,
            "halts": stmt.excluded.halts,
            "days_of_week": stmt.excluded.days_of_week,
        },
    )
    await session.execute(stmt)


async def _upsert_gate(session: AsyncSession, gate_id: str, station_code: str) -> None:
    stmt = pg_insert(Gate).values(
        gate_id=gate_id,
        station_code=station_code,
        name="LC-250 Bolarum",
        lat=LC250_LAT,
        lon=LC250_LON,
        is_primary=True,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[Gate.gate_id],
        set_={
            "station_code": stmt.excluded.station_code,
            "name": stmt.excluded.name,
            "lat": stmt.excluded.lat,
            "lon": stmt.excluded.lon,
            "is_primary": stmt.excluded.is_primary,
        },
    )
    await session.execute(stmt)


async def _upsert_timing(
    session: AsyncSession, gate_id: str, prev_map: dict[str, str], settings
) -> None:
    if not prev_map:
        return
    now = datetime.now(UTC)
    values = [
        {
            "gate_id": gate_id,
            "train_number": tn,
            "prev_station_code": prev,
            "run_time_s": settings.default_run_time_s,
            "gate_lead_s": settings.default_gate_lead_s,
            "updated_at": now,
        }
        for tn, prev in prev_map.items()
    ]
    stmt = pg_insert(GateTrainTiming).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=[GateTrainTiming.gate_id, GateTrainTiming.train_number],
        # Only the timetable-derived column is refreshed. run_time_s/gate_lead_s
        # are learned by pattern mining after first insert; a re-seed must not
        # reset them to the config defaults.
        set_={"prev_station_code": stmt.excluded.prev_station_code},
    )
    await session.execute(stmt)


async def seed(source: str) -> dict[str, int]:
    settings = get_settings()
    gate_id = settings.primary_gate_id
    gate_station = settings.station_code

    trains, schedules, stations = _load_dataset(source)
    prev_map = compute_prev_stations(schedules, gate_station)

    sessionmaker = get_sessionmaker()
    async with sessionmaker() as session:
        await _upsert_stations(session, stations)
        await _upsert_trains(session, trains)
        await _upsert_schedules(session, schedules)
        await _upsert_gate(session, gate_id, gate_station)
        await _upsert_timing(session, gate_id, prev_map, settings)
        await session.commit()

        counts = {
            "stations": await session.scalar(select(func.count()).select_from(Station)),
            "trains": await session.scalar(select(func.count()).select_from(Train)),
            "schedules": await session.scalar(select(func.count()).select_from(Schedule)),
            "gates": await session.scalar(select(func.count()).select_from(Gate)),
            "timing": await session.scalar(
                select(func.count())
                .select_from(GateTrainTiming)
                .where(GateTrainTiming.gate_id == gate_id)
            ),
        }
    return counts


async def _run(source: str) -> dict[str, int]:
    try:
        return await seed(source)
    finally:
        await dispose_engine()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed corridor reference data.")
    parser.add_argument(
        "--source",
        default="samples",
        help="'samples' for the committed dataset, or a path to a data.gov.in CSV.",
    )
    args = parser.parse_args()
    counts = asyncio.run(_run(args.source))
    print(
        f"stations={counts['stations']} trains={counts['trains']} "
        f"schedules={counts['schedules']} gates={counts['gates']} "
        f"timing={counts['timing']}"
    )


if __name__ == "__main__":
    main()
