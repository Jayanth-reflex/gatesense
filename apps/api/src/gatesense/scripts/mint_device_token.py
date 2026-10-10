"""Mint a sensor device token (M8).

Creates/updates a ``sensor_devices`` row storing only the sha256 hash of a fresh
random token, and prints the raw token ONCE. The device (ESP32 firmware or the
phone-CV script) presents the raw token in every event — as the ``token`` field
in the MQTT payload or the ``X-Device-Token`` header on the webhook — and the
backend authenticates by re-hashing and comparing.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import secrets
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.dialects.postgresql import insert as pg_insert

from gatesense.config import get_settings
from gatesense.db import get_sessionmaker
from gatesense.models import SensorDevice


async def _mint(device_id: str, gate_id: str, kind: str) -> str:
    settings = get_settings()
    raw_token = secrets.token_urlsafe(24)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    now = datetime.now(ZoneInfo(settings.timezone))
    stmt = (
        pg_insert(SensorDevice)
        .values(
            id=device_id,
            gate_id=gate_id,
            station_code=settings.station_code,
            kind=kind,
            token_hash=token_hash,
            last_seen=None,
        )
        .on_conflict_do_update(
            index_elements=["id"],
            set_={"gate_id": gate_id, "kind": kind, "token_hash": token_hash},
        )
    )
    async with get_sessionmaker()() as session:
        await session.execute(stmt)
        await session.commit()
    _ = now
    return raw_token


def main() -> None:
    parser = argparse.ArgumentParser(description="Mint a GateSense sensor device token")
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--gate-id", default=get_settings().primary_gate_id)
    parser.add_argument("--kind", default="esp32", choices=["esp32", "phone"])
    args = parser.parse_args()

    raw_token = asyncio.run(_mint(args.device_id, args.gate_id, args.kind))
    print("Device registered.")
    print(f"  device_id : {args.device_id}")
    print(f"  gate_id   : {args.gate_id}")
    print(f"  kind      : {args.kind}")
    print()
    print("RAW TOKEN (shown once — store it in the device now):")
    print(f"  {raw_token}")
    print()
    print("Use it as:")
    print('  • MQTT   : add "token" field to each event payload')
    print("  • Webhook: send header  X-Device-Token: <token>")


if __name__ == "__main__":
    main()
