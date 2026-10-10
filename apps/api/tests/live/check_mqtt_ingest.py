"""Drive the MQTT ingest handler directly with raw payloads — no broker needed.

Covers the authentication rules; it does not exercise the broker connection.
Run through scripts/live-checks.sh (scratch database).
"""

import asyncio
import json
import sys
from datetime import datetime, timezone
from sqlalchemy import text
from gatesense.config import get_settings
from gatesense.db import get_sessionmaker, dispose_engine
from gatesense.mqtt.subscriber import MqttIngest
from gatesense.sim.replay_day import ensure_sim_device, SIM_RAW_TOKEN

ok = []


async def count():
    async with get_sessionmaker()() as s:
        return (
            await s.execute(text("select count(*) from gate_events where source='esp32'"))
        ).scalar()


def payload(device="sim-esp32-lc250", gate="LC-250", **extra):
    return json.dumps(
        {
            "device_id": device,
            "gate_id": gate,
            "event": "DOWN",
            "ts": datetime.now(timezone.utc).isoformat(),
            **extra,
        }
    ).encode()


async def expect(name, body, delta, ingest):
    before = await count()
    await ingest._handle("gatesense/BMO/LC-250/event", body)
    got = await count() - before
    ok.append(got == delta)
    print(f"  {'PASS' if got == delta else 'FAIL'}  {name}  (stored {got}, expected {delta})")


async def main():
    async with get_sessionmaker()() as s:
        await ensure_sim_device(s)
        await s.commit()
        await s.execute(text("delete from gate_events"))
        await s.commit()
    strict = MqttIngest(get_sessionmaker(), get_settings())
    await expect("unknown device, no token -> dropped", payload(device="rogue-01"), 0, strict)
    await expect("known device, missing token -> dropped", payload(), 0, strict)
    await expect("known device, wrong token -> dropped", payload(token="guess"), 0, strict)
    await expect(
        "known device, right token, other gate -> dropped",
        payload(gate="LC-249", token=SIM_RAW_TOKEN),
        0,
        strict,
    )
    await expect("known device, right token -> stored", payload(token=SIM_RAW_TOKEN), 1, strict)
    async with get_sessionmaker()() as s:
        n = (
            await s.execute(text("select count(*) from sensor_devices where id='rogue-01'"))
        ).scalar()
    ok.append(n == 0)
    print(f"  {'PASS' if n == 0 else 'FAIL'}  rogue device was not auto-registered")
    hb = json.dumps(
        {"device_id": "rogue-02", "gate_id": "LC-250", "ts": datetime.now(timezone.utc).isoformat()}
    ).encode()
    await strict._handle("gatesense/BMO/LC-250/status", hb)
    async with get_sessionmaker()() as s:
        n = (
            await s.execute(text("select count(*) from sensor_devices where id='rogue-02'"))
        ).scalar()
    ok.append(n == 0)
    print(f"  {'PASS' if n == 0 else 'FAIL'}  heartbeat from unknown device creates nothing")
    dev = MqttIngest(
        get_sessionmaker(), get_settings().model_copy(update={"mqtt_allow_unregistered": True})
    )
    await expect(
        "dev mode (MQTT_ALLOW_UNREGISTERED=true) still accepts ad-hoc devices",
        payload(device="bench-01"),
        1,
        dev,
    )
    async with get_sessionmaker()() as s:
        await s.execute(text("delete from sensor_devices where id like 'bench-%'"))
        await s.commit()
    await dispose_engine()
    print(f"\n{sum(ok)}/{len(ok)} checks passed")
    sys.exit(0 if all(ok) else 1)


asyncio.run(main())
