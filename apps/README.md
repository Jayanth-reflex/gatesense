# GateSense — real-time railway level-crossing alerts for Bolarum (LC-250)

> **Older app, not in use.** The live gate tracker is in [`tracker/`](../tracker).
> It shares no code with this app. Run the commands below from the repository root.

People near Bolarum station (BMO) can't tell when the railway gate will close or for
how long — waits sometimes cross an hour, and freight, fuel and maintenance trains
that cause the worst closures appear in **no public timetable**. GateSense is an
installable web app that answers three questions at a glance: **is the gate open
now, when does it close next and for how long, and what's the usual pattern?** It
fuses static timetables, polled live-running status, crowdsourced reports, and a
cheap gate sensor (ESP32 or an old phone) that is the only way to see those
invisible freight movements.

Full design rationale: [`claude.md`](../claude.md).

## Architecture

```
 timetable (data.gov.in) ─┐
 live status (mock│rapidapi│ntes) ─┤
                          ├─► FastAPI ──► Postgres
 ESP32 / phone-CV ─MQTT──►│   • poller (APScheduler)      Next.js PWA
 crowd "closed now" ─HTTP►│   • prediction engine   ◄──── (web push + Telegram)
                          │   • state machine (sensor>crowd>prediction)
                          │   • nightly pattern-mining (P50/P90 + freight slots)
```

Prediction confidence is always shown: **HIGH** = live sensor, **MEDIUM** = fresh
crowd report or timetable+live-delay, **LOW** = static timetable only.

## Quickstart

Needs Docker (for Postgres + Mosquitto), [uv](https://docs.astral.sh/uv/) and Node 20+.
No Docker? Any Postgres 16 on `localhost:5432` with a `gatesense` user/database
works too: skip `make up` and run the remaining `bootstrap` steps by hand.

```bash
cp .env.example .env          # defaults work out of the box (mock live-status)
make bootstrap                # db + mosquitto up, migrate, seed, poll, predict
make api-dev                  # API at http://localhost:8000
make web-dev                  # PWA at http://localhost:3000  (separate terminal)
```

Optional, to see the app do interesting things:

```bash
make gen-vapid                # web-push keys -> paste into .env + apps/web/.env.local
make sim-month                # 30 synthetic days of gate events (for patterns)
make mine                     # pattern-mining -> P50/P90 bands + freight slots
make sim-day                  # replay a live day; watch the status card flip
```

## Make targets

| Target | Does |
|---|---|
| `make up` / `up-all` | start infra only / full stack |
| `make migrate` | `alembic upgrade head` |
| `make seed` | idempotent seed from `data/samples` |
| `make poll-once` | one live-status poll |
| `make predict-once` | rebuild closure predictions |
| `make mine` | run pattern-mining now |
| `make sim-day` / `sim-month` / `sim-closure` | simulator modes |
| `make gen-vapid` | generate web-push VAPID keypair |
| `make mint-token DEVICE=…` | mint a sensor device token |
| `make test` | backend pytest + web vitest |
| `make e2e` | full end-to-end smoke (`scripts/e2e.sh`) |
| `make live-checks` | integration checks (auth, crowd rules, push delivery + dedup) in a scratch database |
| `make bootstrap` | fresh clone → working API |

## Data

The committed `data/samples/` bundle (BMO-corridor trains, schedules, station
coords) lets development run with zero setup. For real data, download the
government "Indian Railways Train Time Table" CSV from
[data.gov.in](https://data.gov.in) (login-gated) into `data/raw/`, then
`make seed-raw FILE=data/raw/<file>.csv`. The sample bundle is hand-curated and
should be verified against a real download before production.

## Sensors

Freight/fuel/maintenance trains are invisible to every public API, so the gate
sensor is the most important component, not an optional extra. Three inputs feed the
same event contract (`DOWN` / `UP` / `TRAIN_PASS`):

- **[`firmware/esp32`](../firmware/esp32)** — ESP32 + MPU6050 (boom angle) + SW-420
  (vibration), publishes over MQTT. ~₹2,000–3,500 one-time.
- **[`sensors/phone-cv`](../sensors/phone-cv)** — an old phone / webcam running OpenCV
  frame-differencing, POSTs to the webhook. Near-zero cost.
- **Crowd button** — "gate is closed now" in the PWA; the stopgap before hardware
  and the scaling mechanism for other stations.

## Security defaults

- **Sensors** must present a minted token (`make mint-token DEVICE=...`) on both
  the webhook and MQTT, and may only report the gate they were minted for.
  `MQTT_ALLOW_UNREGISTERED=true` relaxes this for bench testing only.
- **Crowd reports** need two confirmations from different devices *and* different
  IP addresses (`CROWD_REQUIRE_DISTINCT_IPS`). This stops one person faking a
  closure with made-up device ids; the cost is that two real reporters behind the
  same NAT count once. Anonymous reports can never be made fully tamper-proof,
  which is why they only ever earn a MEDIUM confidence badge.
- **Behind a reverse proxy**, set `TRUSTED_PROXY_HOPS` (see the deploy runbooks) or
  every visitor shares one apparent IP.

## Deploy

Local dev is docker-compose; production is a later manual step. Runbooks:
[Fly.io](../infra/deploy/fly.md) (always-on API — the scheduler needs it),
[VPS](../infra/deploy/vps.md) (cheapest all-in-one), [Cloudflare
Pages](../infra/deploy/cloudflare-pages.md) (PWA), [Supabase](../infra/deploy/supabase.md)
(Postgres), [HiveMQ](../infra/deploy/hivemq.md) (MQTT).

## Cost & honesty

Roughly ₹500–2,000/month on free/cheap tiers plus the one-time sensor. AdSense on
hyperlocal Indian traffic earns little — treat this as **community infrastructure**,
not a business. Predictions are best-effort; a wrong "gate open" erodes trust faster
than no prediction, which is why every answer carries a confidence badge and a
"last confirmed" timestamp.

## License & credits

Code: MIT. Station coordinates derive from the
[DataMeet `railways`](https://github.com/datameet/railways) dataset (CC BY 4.0).
Local closure figures are from *The Hans India* (3 Dec 2024) reporting on Bolarum
level crossings — see [`claude.md`](../claude.md) for citations.
