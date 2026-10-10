"""Station geometry parsing.

Reads the committed corridor subset (a GeoJSON FeatureCollection) and also
tolerates the DataMeet ``stations.json`` shape, whose properties variously use
``code``/``station_code`` and ``name``/``station_name``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StationRow:
    code: str
    name: str | None
    lat: float | None
    lon: float | None
    zone: str | None


def _first(props: dict, *keys: str) -> str | None:
    for k in keys:
        v = props.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    return None


def _coords(feature: dict) -> tuple[float | None, float | None]:
    geom = feature.get("geometry") or {}
    coords = geom.get("coordinates")
    # GeoJSON Point order is [lon, lat].
    if isinstance(coords, (list, tuple)) and len(coords) >= 2:
        try:
            return float(coords[1]), float(coords[0])
        except (TypeError, ValueError):
            return None, None
    return None, None


def parse_stations_geojson(path: str | Path) -> list[StationRow]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)

    if isinstance(data, dict):
        features = data.get("features", [])
    elif isinstance(data, list):
        features = data
    else:
        features = []

    rows: list[StationRow] = []
    seen: set[str] = set()
    for feature in features:
        if not isinstance(feature, dict):
            continue
        props = feature.get("properties") or {}
        code = _first(props, "code", "station_code", "Station Code", "STATION_CODE")
        if not code:
            continue
        code = code.upper()
        if code in seen:
            continue
        seen.add(code)
        lat, lon = _coords(feature)
        rows.append(
            StationRow(
                code=code,
                name=_first(props, "name", "station_name", "Station Name"),
                lat=lat,
                lon=lon,
                zone=_first(props, "zone", "zone_code", "Zone"),
            )
        )

    return rows
