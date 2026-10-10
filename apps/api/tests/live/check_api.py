"""Live checks against a running API + Postgres + the fake push endpoint.

Run through scripts/live-checks.sh, which points everything at a scratch
database — this script empties the event/subscription tables as it goes.
"""

import asyncio
import base64
import os
import sys
from datetime import datetime, timedelta, timezone

import httpx
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import serialization
from sqlalchemy import text

from gatesense.db import get_sessionmaker, dispose_engine
from gatesense.sim.replay_day import ensure_sim_device

API = os.environ.get("GATESENSE_CHECK_API", "http://localhost:8011")
HITS = sys.argv[1]
PUSH = os.environ.get("GATESENSE_CHECK_PUSH", "http://127.0.0.1:9911")
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{'  — ' + str(detail) if detail else ''}")


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def browser_keys():
    key = ec.generate_private_key(ec.SECP256R1())
    pub = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return {"p256dh": b64u(pub), "auth": b64u(os.urandom(16))}


def hits():
    return [line for line in open(HITS).read().splitlines() if line]


async def sql(q, **p):
    async with get_sessionmaker()() as s:
        r = await s.execute(text(q), p)
        await s.commit()
        return r.fetchall() if r.returns_rows else None


def now_iso(delta_s=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=delta_s)).isoformat()


async def main():
    async with get_sessionmaker()() as s:
        token = await ensure_sim_device(s)
        await s.commit()
    await sql("delete from crowd_reports")
    await sql("delete from gate_events")
    await sql("delete from sent_notifications")
    await sql("delete from subscriptions")
    c = httpx.AsyncClient(base_url=API, timeout=30)

    def ev(event, gate="LC-250", ts=None):
        return {
            "device_id": "sim-esp32-lc250",
            "gate_id": gate,
            "event": event,
            "ts": ts or now_iso(),
        }

    hdr = {"X-Device-Token": token}

    print("subscriptions")
    r = await c.post(
        "/api/v1/subscribe",
        json={
            "channel": "webpush",
            "gate_id": "LC-250",
            "subscription": {"endpoint": f"{PUSH}/push/alice", "keys": browser_keys()},
        },
    )
    check("webpush subscribe", r.status_code == 200, r.text[:80])
    r = await c.post(
        "/api/v1/subscribe",
        json={
            "channel": "telegram",
            "gate_id": "LC-250",
            "telegram_chat_id": "42",
            "quiet_hours_start": 22,
            "quiet_hours_end": 6,
        },
    )
    stored = await sql("select quiet_hours::text from subscriptions where telegram_chat_id='42'")
    check(
        "overnight quiet hours 22->6 accepted (was HTTP 500)",
        r.status_code == 200 and stored and stored[0][0] == "[22,30)",
        f"{r.status_code} stored={stored}",
    )

    print("sensor webhook")
    r = await c.post("/webhook/sensor", json=ev("DOWN"), headers={"X-Device-Token": "nope"})
    check("bad token -> 401", r.status_code == 401)
    r = await c.post("/webhook/sensor", json=ev("DOWN", gate="LC-249"), headers=hdr)
    check("valid device, someone else's gate -> 403", r.status_code == 403, r.text[:60])
    n0 = len(hits())
    r = await c.post("/webhook/sensor", json=ev("DOWN"), headers=hdr)
    st = (await c.get("/api/v1/gates/LC-250/status")).json()
    check(
        "DOWN -> CLOSED / HIGH / sensor",
        (st["state"], st["confidence"], st["source"]) == ("CLOSED", "HIGH", "sensor"),
        st["detail"],
    )
    await asyncio.sleep(0.5)
    h = hits()[n0:]
    check(
        "gate-closed push actually delivered (was swallowed TypeError)",
        len(h) == 1 and "enc=aes128gcm" in h[0] and "vapid=yes" in h[0],
        h,
    )
    r = await c.post("/webhook/sensor", json=ev("DOWN"), headers=hdr)
    await asyncio.sleep(0.5)
    check("duplicate DOWN in same window does not re-alert", len(hits()) == n0 + 1)
    n1 = len(hits())
    r = await c.post("/webhook/sensor", json=ev("UP", ts=now_iso(-3600)), headers=hdr)
    await asyncio.sleep(0.5)
    check(
        "hour-old buffered event stored but not announced",
        r.status_code == 200 and len(hits()) == n1,
    )

    print("crowd reports (distinct-IP rule on, 1 trusted proxy hop)")
    await sql("delete from gate_events")  # drop sensor layer so crowd is visible
    await sql("update sensor_devices set last_seen = now() - interval '1 day'")

    def rep(dev, event, ip):
        # The left-most X-Forwarded-For entry is what a client could forge; the
        # API is started with one trusted hop, so only `ip` should count.
        return c.post(
            "/api/v1/gates/LC-250/report",
            json={"device_id": dev, "event": event},
            headers={"X-Forwarded-For": f"9.9.9.9, {ip}"},
        )

    r = await c.post(
        "/api/v1/gates/NOPE/report", json={"device_id": "device-aaaa", "event": "DOWN"}
    )
    check(
        "unknown gate -> 404, nothing written",
        r.status_code == 404 and (await sql("select count(*) from crowd_reports"))[0][0] == 0,
    )
    r = await rep("device-aaaa", "DOWN", "10.1.1.1")
    r2 = await rep("device-aaaa", "DOWN", "10.1.1.1")
    check(
        "same device again -> 429",
        r.status_code == 200 and r2.status_code == 429,
        r2.headers.get("retry-after"),
    )
    await asyncio.sleep(1.2)
    r = await rep("device-bbbb", "DOWN", "10.1.1.1")
    check(
        "2 device ids from ONE ip count as 1 confirm", r.json()["confirms_in_window"] == 1, r.json()
    )
    r = await rep("device-cccc", "DOWN", "10.2.2.2")
    st = (await c.get("/api/v1/gates/LC-250/status")).json()
    check(
        "second IP confirms -> CLOSED / MEDIUM / crowd",
        r.json()["confirms_in_window"] == 2
        and (st["state"], st["confidence"], st["source"]) == ("CLOSED", "MEDIUM", "crowd"),
        st["detail"],
    )
    r = await rep("device-dddd", "DOWN", "10.3.3.3")
    n = (await sql("select count(*) from gate_events where source='crowd' and event='DOWN'"))[0][0]
    check(
        "extra confirms do not mint duplicate ground-truth events",
        r.json()["confirms_in_window"] == 3 and n == 1,
        f"crowd DOWN events={n}",
    )
    await rep("device-eeee", "UP", "10.4.4.4")
    st = (await c.get("/api/v1/gates/LC-250/status")).json()
    check("one UP report does not clear a confirmed closure", st["state"] == "CLOSED")
    await rep("device-ffff", "UP", "10.5.5.5")
    st = (await c.get("/api/v1/gates/LC-250/status")).json()
    check(
        "two UP reports reopen it (was stuck CLOSED for 15 min)",
        (st["state"], st["source"]) == ("OPEN", "crowd"),
        st["detail"],
    )
    r = await rep("device-gggg", "DOWN", "10.6.6.6")
    check(
        "old DOWN reports no longer count after the reopen",
        r.json()["confirms_in_window"] == 1,
        r.json(),
    )
    ev_rows = await sql("select event from gate_events where source='crowd' order by ts")
    check(
        "crowd ground truth is exactly DOWN, UP", [e[0] for e in ev_rows] == ["DOWN", "UP"], ev_rows
    )

    print("predicted-closure alerts")
    from gatesense.notify.dispatcher import notify_upcoming_closure
    from gatesense.schemas import ClosureWindowOut

    t = datetime.now(timezone.utc) + timedelta(minutes=3)

    def mk(close, trains):
        return ClosureWindowOut(
            gate_id="LC-250",
            predicted_close=close,
            predicted_open=close + timedelta(minutes=5),
            duration_s=300,
            train_numbers=trains,
            confidence="MEDIUM",
        )

    async with get_sessionmaker()() as s:
        a = await notify_upcoming_closure(s, mk(t, ["47999"]))
        b = await notify_upcoming_closure(
            s, mk(t + timedelta(minutes=6), ["47999"])
        )  # same train, time drifted
        d = await notify_upcoming_closure(
            s, mk(t + timedelta(minutes=1), ["17888"])
        )  # different train, same 5-min bucket
        e = await notify_upcoming_closure(s, mk(t, ["47999", "47998"]))  # merged later
        f = await notify_upcoming_closure(
            s, mk(t + timedelta(minutes=9), ["47998"])
        )  # merged train on its own
    check("first alert delivered", a == 1, a)
    check("same closure re-predicted 6 min later -> no second alert", b == 0, b)
    check("different train in the same 5-min bucket still alerts", d == 1, d)
    check("train merged into an announced closure is not re-announced", (e, f) == (0, 0), (e, f))

    print("delivery failure handling")
    await sql("delete from subscriptions")
    await c.post(
        "/api/v1/subscribe",
        json={"channel": "telegram", "gate_id": "LC-250", "telegram_chat_id": "777"},
    )
    async with get_sessionmaker()() as s:
        g = await notify_upcoming_closure(s, mk(t, ["47555"]))  # no bot token -> send fails
    left = (await sql("select count(*) from sent_notifications where closure_key like '%47555'"))[
        0
    ][0]
    check(
        "failed send releases its claim so the next tick retries",
        g == 0 and left == 0,
        f"sent={g} claims_left={left}",
    )
    await sql("delete from subscriptions")
    await c.post(
        "/api/v1/subscribe",
        json={
            "channel": "webpush",
            "gate_id": "LC-250",
            "subscription": {"endpoint": f"{PUSH}/gone/bob", "keys": browser_keys()},
        },
    )
    async with get_sessionmaker()() as s:
        await notify_upcoming_closure(s, mk(t, ["47666"]))
    check(
        "410 Gone prunes the dead subscription",
        (await sql("select count(*) from subscriptions"))[0][0] == 0,
    )

    await c.aclose()
    await dispose_engine()
    print(f"\n{sum(results)}/{len(results)} checks passed")
    sys.exit(0 if all(results) else 1)


asyncio.run(main())
