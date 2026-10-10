"""Timetable parsing for the BMO corridor.

Two entry points produce the *same* row shapes so the seeder is source-agnostic:

- ``parse_sample_csvs`` reads the committed hand-curated fallback dataset.
- ``parse_datagov_csv`` reads a real data.gov.in "Indian Railways Train Time
  Table" export, filtering to the eight corridor stations.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import time
from pathlib import Path

# The stretch of the Secunderabad–Manmad / Medchal MMTS line we care about.
CORRIDOR_STATIONS: frozenset[str] = frozenset(
    {"BMO", "BOZ", "ALW", "CVB", "MJF", "GDPL", "MED", "SC"}
)


@dataclass(frozen=True)
class TrainRow:
    number: str
    name: str | None
    type: str | None  # MMTS / EXP / PASS / ...


@dataclass(frozen=True)
class ScheduleRow:
    train_number: str
    station_code: str
    arr: time | None
    dep: time | None
    day_offset: int
    distance_km: float | None
    halts: bool | None
    days_of_week: str


def _parse_hhmm(raw: str | None) -> time | None:
    """Sample CSV clock: 'HH:MM' (also tolerates 'HH:MM:SS')."""
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    parts = s.split(":")
    try:
        h = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        return None
    if not (0 <= h < 24 and 0 <= m < 60):
        return None
    return time(hour=h, minute=m)


def _parse_hhmmss(raw: str | None) -> time | None:
    """data.gov.in clock: 'HH:MM:SS'. '00:00:00' is the origin/no-stop sentinel
    (no corridor train legitimately crosses BMO at midnight), so treat it as
    absent rather than as a real 00:00 time."""
    if raw is None:
        return None
    s = raw.strip()
    if not s or s == "00:00:00":
        return None
    return _parse_hhmm(s)


def _infer_type(number: str) -> str:
    # 47xxx are the Hyderabad MMTS EMU services; everything else here is an
    # express/passenger long-distance train.
    return "MMTS" if number.startswith("47") else "EXP"


def _to_bool(raw: str | None) -> bool | None:
    if raw is None:
        return None
    s = raw.strip().lower()
    if s in ("true", "t", "1", "yes", "y"):
        return True
    if s in ("false", "f", "0", "no", "n"):
        return False
    return None


def _to_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_sample_csvs(
    trains_csv: str | Path, schedules_csv: str | Path
) -> tuple[list[TrainRow], list[ScheduleRow]]:
    trains: list[TrainRow] = []
    with open(trains_csv, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            number = (row.get("number") or "").strip()
            if not number:
                continue
            trains.append(
                TrainRow(
                    number=number,
                    name=(row.get("name") or "").strip() or None,
                    type=(row.get("type") or "").strip() or None,
                )
            )

    schedules: list[ScheduleRow] = []
    with open(schedules_csv, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            tn = (row.get("train_number") or "").strip()
            sc = (row.get("station_code") or "").strip()
            if not tn or not sc:
                continue
            try:
                day_offset = int((row.get("day_offset") or "0").strip() or 0)
            except ValueError:
                day_offset = 0
            schedules.append(
                ScheduleRow(
                    train_number=tn,
                    station_code=sc,
                    arr=_parse_hhmm(row.get("arr")),
                    dep=_parse_hhmm(row.get("dep")),
                    day_offset=day_offset,
                    distance_km=_to_float(row.get("distance_km")),
                    halts=_to_bool(row.get("halts")),
                    days_of_week=(row.get("days_of_week") or "DAILY").strip() or "DAILY",
                )
            )

    return trains, schedules


def parse_datagov_csv(path: str | Path) -> tuple[list[TrainRow], list[ScheduleRow]]:
    """Parse a data.gov.in 'Indian Railways Train Time Table' CSV.

    Expected columns: Train No, Train Name, SEQ, Station Code, Station Name,
    Arrival time, Departure time, Distance, Source Station, ... Only rows whose
    Station Code is in the corridor are kept.
    """
    trains: dict[str, TrainRow] = {}
    schedules: list[ScheduleRow] = []

    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        # Column names occasionally drift in casing/spacing between exports;
        # resolve each once against the actual header.
        field = _field_resolver(reader.fieldnames or [])
        for row in reader:
            number = (row.get(field("train no"), "") or "").strip()
            station = (row.get(field("station code"), "") or "").strip().upper()
            if not number or station not in CORRIDOR_STATIONS:
                continue

            if number not in trains:
                trains[number] = TrainRow(
                    number=number,
                    name=(row.get(field("train name"), "") or "").strip() or None,
                    type=_infer_type(number),
                )

            arr = _parse_hhmmss(row.get(field("arrival time")))
            dep = _parse_hhmmss(row.get(field("departure time")))
            # A train that stops has distinct arr/dep; a pass-through repeats the
            # same clock. Origin rows carry only a departure (arr sentinelled off).
            halts = bool(arr and dep and arr != dep)
            schedules.append(
                ScheduleRow(
                    train_number=number,
                    station_code=station,
                    arr=arr,
                    dep=dep,
                    day_offset=0,  # data.gov.in export carries no day column
                    distance_km=_to_float(row.get(field("distance"))),
                    halts=halts,
                    days_of_week="DAILY",
                )
            )

    return list(trains.values()), schedules


def _field_resolver(fieldnames: list[str]):
    """Map a lowercased logical name to the real header key (case/space tolerant)."""
    lookup = {name.strip().lower(): name for name in fieldnames}

    def resolve(logical: str) -> str:
        # Return the real header if present, else the logical key so row.get
        # simply yields None for a genuinely missing column.
        return lookup.get(logical, logical)

    return resolve
