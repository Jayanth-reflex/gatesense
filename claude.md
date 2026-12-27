# System Design Document — "GateSense": Real-Time Railway Level-Crossing Alert System for Bolarum (BMO)

> **Older design, not in use.** This describes the app in `apps/`, `firmware/`, `sensors/` and `infra/`.
> The live gate tracker is in [`tracker/`](tracker), and [its README](tracker/README.md) describes how it works.

## The Solution, Explained Simply

**The problem:** People near Bolarum station cannot tell when the railway gate will close or how long it will stay shut. Waits sometimes cross an hour, and the only alternative is a 10-12 km detour. Passenger trains are only half the story: goods, fuel and maintenance trains appear in no public timetable and cause many of the worst closures.

**The idea:** A simple website (installable on a phone like an app) that answers three questions at a glance:

1. **Is the gate open right now?** Live status with a "last confirmed at" time.
2. **When does it close next, and for how long?** For example: "Gate will close at ~14:05 for ~12 minutes, next opening around 14:17."
3. **What is the usual pattern?** For example: "Between 17:00 and 18:00 the gate typically closes 4 times, about 5 minutes each, up to 9 minutes."

**How it works, in three data layers (each covers the previous one's blind spot):**

1. **Official timetables (free):** which passenger trains should cross Bolarum and when.
2. **Live running status (polled every few minutes):** how late each of those trains actually is, so predicted closure times shift in real time.
3. **A small sensor at the gate itself (one-time ~₹2,000-3,500):** an ESP32 chip sensing the gate boom's angle, or an old phone camera watching it. This records when the gate actually went down and up. It is also the only way to detect goods, fuel and maintenance trains, because they are invisible in every public API.

Every real closure the sensor records feeds the history, so the app keeps learning patterns like "the gate usually closes at XX:YY and takes up to Z minutes to reopen." Users get free alerts (browser push or Telegram) a few minutes before an expected closure. Until the sensor is installed, a "gate is closed now" button lets anyone standing at the gate report the status; this crowdsourcing is the stopgap now and the scaling mechanism for other stations later.

**Cost:** roughly ₹500-2,000 per month on free hosting tiers plus the one-time sensor. Ads may offset part of this, not all of it, so treat it as community infrastructure.

The rest of this document is the full technical design: data sources, architecture, data models, code samples, sensor plan, prediction math, deployment and rollout.

## TL;DR
- Build a Next.js PWA + FastAPI backend that fuses (a) static timetables from data.gov.in, (b) polled live-running status from an unofficial IRCTC/RapidAPI provider or a self-hosted NTES scraper, and (c) a local ESP32/old-phone sensor at the gate — because freight, fuel and maintenance trains that cause the worst closures are **invisible in every public passenger API**, the sensor is the single most important component, not an optional extra.
- Realistic monthly cost is ₹500–₹2,000 on free/cheap tiers (Cloudflare Pages + a ~€4 Hetzner/Contabo VPS or Fly.io free allowance + Supabase free + HiveMQ free); AdSense on a hyperlocal Indian-traffic utility site will likely earn only a few hundred to a couple-thousand rupees/month, so treat this as a public-good/community project, not a business.
- Ship in phases: MVP (timetable + predicted closure windows + crowdsourced "gate closed now" button) → one hardware sensor → historical pattern mining (P50/P90 closure bands) → multi-station registry. Be honest with users via confidence badges; a wrong "gate open" prediction erodes trust faster than no prediction.

## Key Findings

### Data-source reality
- **There is no *open* public NTES API.** CRIS built an API gateway — **"Project Pravah," launched 15 August 2021** — which, per WSO2's CRIS case study, exposes APIs from groups including NTES and FOIS and now handles "a substantial volume of 1.25 million API calls daily across 140+ APIs and 600+ resources" serving "19 tenant groups and 45+ consumers." Critically, this is **controlled B2B/B2C tenant access, not open self-serve public endpoints** — a hobbyist cannot simply sign up. So in practice all independent apps still either scrape NTES or crowdsource.
- **"Live Station" is the killer query.** NTES's "Live Station" feature lists all trains expected to arrive/depart/pass a station in the next 2–8 hours — exactly what a gate predictor needs for BMO. It is reachable via unofficial APIs or scraping, not an official self-serve endpoint.
- **Freight is invisible.** Passenger APIs (NTES-derived) do not carry goods/fuel/maintenance trains. FOIS tracks freight but is a commercial/customer-facing consignment system (FNR-based lookup over SMS/web), not a public live-position feed for a station. This is the central design constraint.
- **Static timetable is free and legal:** data.gov.in's "Indian Railways Train Time Table" catalog contains **exactly 2,810 trains** (per the DataMeet Google Group: "OGD (data.gov.in) released a set of trains details... 2810 trains to be specific"). The **datameet/railways GitHub repo** (CC BY 4.0) adds "~8900 station coordinates that we scraped... Most of these have station codes" — a 1.78 MB GeoJSON `stations.json` FeatureCollection plus train schedules.
- **No GTFS/GTFS-RT for Indian Railways or Hyderabad MMTS** is published on IUDX or Telangana open data as of this research; IUDX supports the GTFS standard but no live IR feed was found.

### Bolarum context
- Bolarum (BMO), South Central Railway, ~596 m elevation, 3 platforms, on the Secunderabad–Manmad line and the Secunderabad–Bolarum / Secunderabad–Medchal MMTS route. On **8 April 2023, PM Narendra Modi flagged off 13 new MMTS services on the Secunderabad–Bolarum–Medchal (28 km) route**, expanding the network to 90 km/44 stations (Eastern Railway official tweet, 8 Apr 2023: "Flagging off 13 New MMTS services in the suburban section of Hyderabad-Secunderabad twin city region. Expansion to 90km (44 stations) from existing 48km (28 stations)"). Around 37–86 trains touch BMO depending on the counting method.
- Neighbouring stations: toward Secunderabad — Bolarum Bazar (BOZ), Alwal (ALW), Cavalry Barracks (CVB), Safilguda, Malkajgiri (MJF); toward Manmad/Medchal — Gundla Pochampalli (GDPL), Medchal (MED). BMO→BOZ ~2 km, BMO→GDPL ~5 km.
- Local press documents the exact pain. **The Hans India ("Residents raise brouhaha over lack of RUB/ROB at Malkajgiri," 3 Dec 2024)**: "Hundreds of motorists are forced to wait at least 25 times a day at the Level Crossings (LC) in Bolarum, the LC-249, LC-255, or LC-250, and also at the LC at Alwal, near Loyola College." **Murali Krishna, president of the Federation of New Bolarum Colonies (FNBC)**, told the paper: "The traffic near LC 250 has been increasing significantly, with freight and express trains passing every 15 to 20 minutes. As a result, the gates open only once or twice an hour"; a resident adds "every 10 to 15 minutes rail gates get closed." An ROB at LC-250 Bolarum has been proposed for over a decade but stalled on GHMC alignment and 50:50 state/centre cost-sharing.

### Gate operation
- Indian Railways rulebooks (GR/SR Chapter XVI, SR 16.03; SEM-II Ch.14; IRPWM Ch.9) do **not** define a fixed "X minutes before" closure time. Closure is **event-driven by interlocking**: for an interlocked gate inside station limits, the Station Master cannot take the protecting signal "off" until "the LC gates are closed and locked to the road traffic" and the gateman has exchanged a Private Number (an assurance "he kept the gate of the level crossing closed and secured against road traffic for the passage of the train"). So gate-down precedes signal-clear which precedes the train entering the block section — practically several minutes of lead time, longer for a train that will also stop at the adjacent station.
- Reopening rule (SR 16.03(iv)): gates reopen only after the last vehicle clears the crossing "by two vehicles length." Analogous urban interlocked crossings observe ~3–5.5 minutes closed per train (UK observation, mechanistically identical; use as illustrative only).

## Details

### 1. Architecture (ASCII)

```
                          ┌──────────────────────────────────────────┐
                          │              DATA SOURCES                 │
                          │                                           │
  Static timetable ───────┤ data.gov.in CSV, DataMeet GeoJSON         │
  (batch, monthly)        │                                           │
                          │ Unofficial live-status API (RapidAPI)     │
  Live running status ────┤   OR self-hosted NTES "Live Station"      │
  (poll every 2–5 min)    │   scraper (Playwright + proxy)            │
                          └───────────────┬───────────────────────────┘
                                          │ HTTPS
                                          ▼
   ESP32 / old phone ──MQTT/HTTPS──►  ┌─────────────────────────────┐
   at the gate boom                  │   INGESTION LAYER (FastAPI)  │
   (gate_event: DOWN/UP,             │  /webhook/sensor  /poll/*   │
    train_detected)                  │  MQTT subscriber (HiveMQ)   │
                                     └──────────────┬──────────────┘
   Crowd "gate closed now" ──────────►              │
   button (PWA)                                     ▼
                                     ┌─────────────────────────────┐
                                     │   CORE SERVICES (FastAPI)   │
                                     │  • Scheduler / poller (APS) │
                                     │  • Prediction engine        │
                                     │  • Pattern-mining job (cron)│
                                     │  • Notification dispatcher  │
                                     └──────┬───────────────┬──────┘
                                            │               │
                             ┌──────────────▼──┐   ┌────────▼─────────┐
                             │ PostgreSQL       │   │ Redis (optional) │
                             │ (Supabase free)  │   │ live status cache│
                             │ + TimescaleDB opt│   │ + rate-limit     │
                             └──────────────────┘   └──────────────────┘
                                            │
                        ┌───────────────────┼────────────────────┐
                        ▼                    ▼                    ▼
                 Web Push (VAPID)      Telegram Bot         Next.js PWA
                 (free)                (free)               (Cloudflare Pages)
                                                            AdSense slots
```

**Component notes**
- **Poller**: an APScheduler/cron job hits the live-status source every 2–5 min for each train in the day's BMO schedule window; caches to Redis; writes `live_positions`.
- **Prediction engine**: converts scheduled time + observed delay at previous station + inter-station run time into a predicted crossing time and a closure window `[t_close, t_open]`.
- **Sensor ingestion**: authoritative ground-truth of the gate; overrides predictions when present; also the only detector of freight/maintenance movements.
- **Pattern-mining**: nightly job aggregates `gate_events` into per-train and per-time-slot closure statistics.

### 2. Data-source landscape table

| Source | Type | Cost | Reliability | Legal / ToS notes |
|---|---|---|---|---|
| data.gov.in IR time-table (2,810 trains) | Static CSV | Free | High (but stale between releases) | Government Open Data licence; free reuse |
| DataMeet `railways` GitHub (~8,900 stations) | Static GeoJSON | Free | Medium (community, dated) | CC BY 4.0, community |
| Unofficial IRCTC API (RapidAPI, e.g. IRCTCAPI/irctc1) | REST live status, trains-between-stations | Free tier ~limited calls; paid ~$9.99–$150/mo | Medium; provider-dependent uptime | Explicitly "not affiliated / not official"; ToS risk; provider can vanish |
| Self-hosted NTES scraper | Scrape "Live Station"/"Spot your train" | Server + proxy cost | Fragile: captcha, rate-limit, IP block, markup changes | Scraping govt site — grey area; respect robots/load; expect breakage |
| Where Is My Train / RailYatri | App (crowdsourced + NTES) | No public API | High data quality | No official API; reverse-engineering discouraged |
| erail.in / indiarailinfo.com | Scrapeable web timetables; IRI has crowd-sourced sightings | Free | Medium | Community sites; disclaimers; be gentle |
| CRIS "Project Pravah" gateway (NTES/FOIS APIs) | Controlled tenant B2B/B2C | Partnership/negotiated | High | Not open self-serve; 45+ approved consumers only |
| FOIS | Freight consignment (FNR lookup) | Free portal, no live station feed | N/A for our use | Not a public position API |
| **Local sensor (ESP32/phone)** | Ground-truth gate + freight | Hardware only | **Highest for THIS gate** | You own the device on private property |
| Crowd "gate closed" button | User reports | Free | Medium, improves with volume | Your own users |

### 3. Data models (PostgreSQL DDL, abbreviated)

```sql
CREATE TABLE stations (
  code TEXT PRIMARY KEY,           -- 'BMO'
  name TEXT NOT NULL,
  lat DOUBLE PRECISION, lon DOUBLE PRECISION,
  zone TEXT, timezone TEXT DEFAULT 'Asia/Kolkata'
);

CREATE TABLE trains (
  number TEXT PRIMARY KEY,         -- '47234'
  name TEXT, type TEXT,            -- MMTS/EXP/DEMU/FREIGHT/MAINT
  is_scheduled BOOLEAN DEFAULT TRUE
);

CREATE TABLE schedules (          -- static timetable rows
  id BIGSERIAL PRIMARY KEY,
  train_number TEXT REFERENCES trains(number),
  station_code TEXT REFERENCES stations(code),
  arr TIME, dep TIME, day_offset INT DEFAULT 0,
  distance_km DOUBLE PRECISION, halts BOOLEAN,
  days_of_week TEXT DEFAULT 'DAILY'
);

CREATE TABLE live_positions (
  id BIGSERIAL PRIMARY KEY,
  train_number TEXT, observed_at TIMESTAMPTZ,
  last_station TEXT, delay_min INT,
  next_station TEXT, eta_next TIMESTAMPTZ,
  source TEXT                     -- 'rapidapi'|'scrape'|'crowd'
);

CREATE TABLE gate_events (        -- ground truth from sensor/crowd
  id BIGSERIAL PRIMARY KEY,
  station_code TEXT, gate_id TEXT,     -- 'LC-250'
  event TEXT,                          -- 'DOWN'|'UP'|'TRAIN_PASS'
  ts TIMESTAMPTZ,
  source TEXT,                         -- 'esp32'|'phone_cv'|'crowd'
  confidence REAL
);

CREATE TABLE closure_predictions (
  id BIGSERIAL PRIMARY KEY,
  gate_id TEXT, train_number TEXT,
  predicted_close TIMESTAMPTZ, predicted_open TIMESTAMPTZ,
  p50_duration_s INT, p90_duration_s INT,
  confidence REAL, model_version TEXT,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE sensor_devices (
  id TEXT PRIMARY KEY, gate_id TEXT, station_code TEXT,
  kind TEXT,                       -- 'esp32'|'phone'
  last_seen TIMESTAMPTZ, battery_pct INT, fw_version TEXT
);

CREATE TABLE subscriptions (       -- web push / telegram
  id BIGSERIAL PRIMARY KEY,
  channel TEXT,                    -- 'webpush'|'telegram'
  endpoint TEXT, p256dh TEXT, auth TEXT,   -- webpush
  telegram_chat_id TEXT,
  gate_id TEXT, quiet_hours INT4RANGE,
  created_at TIMESTAMPTZ DEFAULT now()
);
```

Pydantic equivalent for the sensor payload:

```python
from pydantic import BaseModel
from datetime import datetime

class GateEventIn(BaseModel):
    device_id: str
    gate_id: str
    event: str          # DOWN | UP | TRAIN_PASS
    ts: datetime
    confidence: float = 1.0
    battery_pct: int | None = None
```

### 4. Sample code

**(a) Live-station poller**
```python
import httpx, asyncio
from datetime import datetime, timezone

RAPIDAPI = {"X-RapidAPI-Key": KEY, "X-RapidAPI-Host": HOST}

async def poll_train(client, number):
    r = await client.get(f"https://{HOST}/api/v1/liveTrainStatus",
                         params={"trainNo": number, "startDay": "0"},
                         headers=RAPIDAPI, timeout=15)
    d = r.json().get("data", {})
    return {
        "train_number": number,
        "observed_at": datetime.now(timezone.utc),
        "last_station": d.get("current_station"),
        "delay_min": int(d.get("delay", 0) or 0),
        "next_station": d.get("upcoming_station"),
        "source": "rapidapi",
    }

async def poll_all(numbers):
    async with httpx.AsyncClient() as c:
        # small concurrency to respect rate limits
        sem = asyncio.Semaphore(3)
        async def guarded(n):
            async with sem: return await poll_train(c, n)
        return await asyncio.gather(*[guarded(n) for n in numbers])
```

**(b) Prediction function**
```python
def predict_closure(sched_dep, delay_min, run_time_s,
                    p50_dur_s, p90_dur_s, gate_lead_s=180):
    """
    sched_dep: scheduled dep/arr at the station BEFORE the gate
    run_time_s: median travel time from that station to the gate
    gate_lead_s: seconds gate closes BEFORE train reaches crossing
    """
    from datetime import timedelta
    cross = sched_dep + timedelta(minutes=delay_min) + timedelta(seconds=run_time_s)
    t_close = cross - timedelta(seconds=gate_lead_s)
    # P50/P90 are close->open durations, so add them to t_close (not cross)
    t_open  = t_close + timedelta(seconds=p50_dur_s)
    return {
        "predicted_close": t_close,
        "predicted_open":  t_open,
        "p90_open": t_close + timedelta(seconds=p90_dur_s),
    }
```

**(c) FastAPI sensor webhook**
```python
from fastapi import FastAPI, Header, HTTPException
app = FastAPI()

@app.post("/webhook/sensor")
async def sensor_event(ev: GateEventIn, x_device_token: str = Header(...)):
    if not valid_token(ev.device_id, x_device_token):
        raise HTTPException(401)
    await db.execute(insert_gate_event, ev.dict())
    if ev.event == "DOWN":
        await set_live_status(ev.gate_id, "CLOSED", ts=ev.ts, src="sensor")
        await dispatch_push(ev.gate_id, "🚧 Gate just closed at Bolarum")
    elif ev.event == "UP":
        await set_live_status(ev.gate_id, "OPEN", ts=ev.ts, src="sensor")
    return {"ok": True}
```

**(d) ESP32 sketch outline (tilt + vibration, WiFi + MQTT)**
```cpp
// MPU6050 on the boom detects vertical->horizontal rotation (gate down)
// SW-420 confirms approaching-train vibration
#include <WiFi.h>
#include <PubSubClient.h>
#include <Wire.h>
// ... MPU6050 init ...

void loop() {
  float pitch = readPitchDeg();               // ~90 = up, ~0 = horizontal(down)
  bool vib = digitalRead(SW420_PIN);
  static bool gateDown = false;
  bool nowDown = pitch < 30.0;                 // boom lowered
  if (nowDown != gateDown) {
    gateDown = nowDown;
    publishEvent(gateDown ? "DOWN" : "UP");    // MQTT topic gate/LC-250/event
  }
  if (vib) publishEvent("TRAIN_PASS");
  delay(500);                                  // debounce + power
}
```

**(e) Web Push subscription (browser)**
```javascript
const reg = await navigator.serviceWorker.register('/sw.js');
const sub = await reg.pushManager.subscribe({
  userVisibleOnly: true,
  applicationServerKey: urlB64ToUint8Array(VAPID_PUBLIC_KEY)
});
await fetch('/api/subscribe', {method:'POST',
  headers:{'Content-Type':'application/json'},
  body: JSON.stringify({channel:'webpush', subscription: sub, gate_id:'LC-250'})});
```
Backend send with `pywebpush`:
```python
from pywebpush import webpush
def push(sub, title, body):
    webpush(subscription_info=sub,
            data=json.dumps({"title": title, "body": body}),
            vapid_private_key=VAPID_PRIVATE,
            vapid_claims={"sub": "mailto:you@example.com"})
```

### 5. Prediction methodology (concrete)
- **Scheduled baseline**: from `schedules`, the crossing time at BMO ≈ dep at previous station + run time. BMO↔BOZ ≈ 2 km; MMTS run ~2–4 min between adjacent halts.
- **Delay adjustment**: `predicted_cross = scheduled_cross + delay_at_prev_station`. Poll every 2–5 min.
- **Gate lead time**: no IR statutory number exists; model it as a per-gate learned constant `gate_lead_s`, initialised at ~180 s and refined from sensor data (time between `DOWN` and `TRAIN_PASS`).
- **Closure duration bands**: from historical `gate_events`, compute per bucket (train_type × hour-of-day × day-of-week):
  - `P50 = median(open_ts − close_ts)`, `P90 = 90th percentile`.
  - Display "Gate usually closes ~17:04, stays shut ~4 min (up to 8 min)."
- **Model progression**: start with rolling averages / percentiles (robust, explainable) → only later consider gradient boosting (features: train_type, hour, dow, upstream delay, back-to-back train flag). Avoid over-engineering.
- **Freight/maintenance**: cannot be predicted from APIs. Learn recurring freight *paths/slots* from sensor `TRAIN_PASS` events that do NOT correlate with any scheduled passenger train — surface as "unscheduled train often seen ~02:40–03:10." This directly matches the FNBC observation that "freight and express trains [pass] every 15 to 20 minutes."
- **Confidence**: `HIGH` when a live sensor is up; `MEDIUM` when live API delay is fresh (<10 min); `LOW` when only static timetable. Always show the badge.

### 6. Sensor module BOM (approx INR)

| Item | Purpose | ~₹ |
|---|---|---|
| ESP32 DevKit (WiFi) | MCU + connectivity | 350–500 |
| MPU6050 accelerometer/gyro | Boom angle (down/up) | 80–120 |
| SW-420 vibration sensor | Approaching-train rumble | 60–100 |
| Reed switch + magnet (alt/confirm) | Direct gate-closed contact | 40–80 |
| IR break-beam OR HC-SR04 ultrasonic (optional) | Train presence | 100–250 |
| 18650 cells ×2 + holder + TP4056 | Battery | 250–400 |
| 6V/5W solar panel + charge ctrl | Off-grid power | 400–700 |
| Weatherproof IP65 enclosure | Outdoor protection | 200–400 |
| SIM800L + prepaid SIM (if no WiFi) | GSM fallback | 300–500 + data |
| Misc (wires, buck converter, mounts) | — | 150–300 |
| **Total (WiFi, solar)** | | **~₹2,000–₹3,500** |

**Old-phone camera alternative**: near-zero hardware cost. Run on-device frame-differencing (OpenCV) or a TFLite/EfficientDet-Lite0 model to detect boom position or train motion in a fixed ROI; POST events to `/webhook/sensor`. Considerations: heat/battery if screen stays on (disable screen, keep charging, ventilate), needs a stable mount with a clear view of the boom, Wi-Fi reachable. Frame-differencing on a static ROI is the pragmatic first approach; a trained model only if lighting/occlusion demands it.

**Privacy/legal**: Camera on your own private property pointing at a public road/level crossing is generally acceptable in India, but do not trespass on railway land (Railways Act §147 penalises trespass) and avoid mounting on railway property. Keep processing on-device and transmit only events (DOWN/UP/TRAIN_PASS), not video, which also saves bandwidth and sidesteps most privacy concerns.

**Ingestion pattern**: prefer MQTT (ESP32 → HiveMQ free broker → backend subscriber) for lightweight pub/sub; HTTPS webhook is fine for the phone. Authenticate each device with a token.

### 7. Notification strategy comparison

| Channel | Setup cost | Per-message cost | India fit | Notes |
|---|---|---|---|---|
| **Web Push (VAPID)** | Free | Free | Good (PWA, incl. iOS 16.4+) | Best default; survives closed tab; needs HTTPS + service worker |
| **Telegram bot** | Free | Free (unlimited) | Good, tech-savvy users | Zero-cost broadcast, inline buttons; great for a "gate alerts" channel |
| **WhatsApp Business API** | BSP fee ₹999–₹16,999/mo | Utility ~₹0.115; marketing ~₹0.86/msg (India, post-Jul 2025 per-message pricing) | Highest reach in India | Costly + template approval + 24-h window; overkill for a free utility |
| **SMS** | DLT registration hassle | Per SMS | Universal but clunky | DLT template registration friction; keep as last resort |
| **Email** | Free tiers | ~Free | Low urgency fit | Poor for time-critical "gate closing in 3 min" |

Recommendation: **Web Push + Telegram** (both free) at launch; skip WhatsApp/SMS until there's a funding reason.

### 8. Tech stack & deployment

- **Frontend**: Next.js PWA (React, TypeScript) on **Cloudflare Pages** (free) or Vercel free. Service worker for web push + offline timetable cache.
- **Backend**: **FastAPI** (Python) — matches the poller, prediction and pywebpush code. APScheduler for polling/cron.
- **DB**: **Supabase** free Postgres (500 MB) or SQLite for the very first MVP; add TimescaleDB/partitioning when `live_positions`/`gate_events` grow.
- **Cache/queue**: Redis (Upstash free tier) — optional until scale.
- **MQTT**: **HiveMQ Cloud Serverless free** (up to 100 device connections, no SLA) or EMQX Serverless free tier; fine for a handful of gates. Self-host Mosquitto on the VPS if you exceed the 100-connection cap.
- **Hosting for backend**: Fly.io free allowance, Render free (sleeps), or a **Hetzner/Contabo VPS (~€4–5/mo)** for an always-on poller + optional self-hosted MQTT (Mosquitto) — the VPS is the more reliable choice for continuous polling.
- **Monthly cost estimate**: Cloudflare Pages ₹0 + Supabase ₹0 + HiveMQ free ₹0 + VPS ~₹400–₹900 + domain ~₹80/mo amortised + optional paid API tier ~₹800 (only if scraping proves too fragile) ≈ **₹500–₹2,000/month**.

### 9. Ad monetization reality
- AdSense on Indian, hyperlocal, low-session-depth utility traffic yields low RPM: **Indian AdSense Page RPM averages roughly $0.50–$3.00 (₹40–₹250) per MakeMoney.net.in's 2024–25 data**, and Showeblogin notes "Indian publishers sometime gets AdSense RPM... very low i.e. ₹45." A community gate site of, say, 30k–100k monthly pageviews plausibly earns **only a few hundred to a couple-thousand rupees/month** — likely below the VPS + hardware cost initially.
- Payout threshold is $100 accrued; Indian ad-block rates are high (20–35%). Treat AdSense as partial offset, not profit. Consider it a public good; explore local sponsorship or a "buy me a coffee"/UPI tip as alternatives.

### 10. Phased rollout roadmap
1. **MVP (weeks 1–4)**: static timetable for BMO + best-effort live status (unofficial API) + predicted closure windows + **crowdsourced "gate closed now" button** + web-push/Telegram alerts. No hardware.
2. **Sensor (weeks 5–8)**: deploy one ESP32 (MPU6050 + SW-420) or old-phone CV at LC-250; ground-truth `gate_events`; sensor overrides predictions; start detecting freight.
3. **ML/patterns (weeks 9–14)**: nightly pattern-mining; P50/P90 closure bands; per-time-slot "usually closes at…"; learn recurring freight slots.
4. **Multi-station (later)**: station registry generalises; per-gate sensor fleet; crowdsourcing fills gaps where no sensor exists; onboard other Secunderabad-area LCs (Alwal near Loyola College, Malkajgiri LC-249/255).

### 11. Risks & mitigations
- **API instability (captcha/rate-limit/IP block/provider disappears)**: keep static timetable as fallback; abstract the live-status source behind one interface; cache aggressively; make the sensor the source of truth.
- **Legal/ToS (scraping NTES, unofficial APIs)**: prefer open data + your own sensor; throttle scrapers; display disclaimers; be ready to drop a source.
- **Freight invisibility**: set user expectations explicitly; rely on sensor + crowd for unscheduled trains.
- **Sensor vandalism/theft**: cheap, concealed enclosure on private property; phone option is disposable; design for graceful degradation to prediction-only.
- **Prediction errors eroding trust**: confidence badges; never claim certainty; prefer "gate likely closing soon" over false "open"; show last sensor/crowd confirmation timestamp.
- **Battery/connectivity outages**: solar + battery; GSM fallback; `last_seen` monitoring and a "sensor offline" UI state.

## Recommendations
1. **Start with the MVP + crowdsource button this month** — it's free, legal (open data), and immediately useful; the button also bootstraps `gate_events` before any hardware.
2. **Prioritise one physical sensor at LC-250** over API polishing — it's the only way to see freight and the only high-confidence signal. ESP32 + MPU6050 + SW-420 (~₹2,000–₹3,500) or an old phone.
3. **Use Web Push + Telegram only**; do not pay for WhatsApp/SMS.
4. **Keep costs at VPS+domain (~₹500–₹1,000/mo)**; don't buy a paid API tier until scraping/free tier demonstrably fails.
5. **Treat this as community infrastructure**, not a revenue play — AdSense won't cover much; consider UPI tips or a local sponsor.
- **Thresholds that change the plan**: if the unofficial API stays reliable >95% for a month, defer scraping; if sensor confidence proves high, down-weight API polling; if pageviews exceed ~200k/month with decent RPM, revisit monetization and multi-station scale-out; if HiveMQ free 100-connection limit is hit, move to self-hosted Mosquitto on the VPS; if freight becomes >50% of closures (plausible given FNBC's "every 15–20 minutes" claim), the sensor becomes mandatory, not optional.

## Caveats
- No *open* public IR/NTES API exists; CRIS's Project Pravah gateway (launched 15 Aug 2021) is controlled tenant access, not self-serve, so all practical live options remain unofficial/fragile or crowdsourced.
- Freight, fuel and maintenance trains do not appear in any public passenger API — this is a hard limitation, not a temporary gap.
- Indian Railways has no fixed statutory "gate closes X minutes before train" rule; closure is interlocking/event-driven (gate closed+locked → private number → signal off → line clear), so `gate_lead_s` must be learned per gate.
- Train counts for BMO vary by source (~37 to ~86) and counting method; treat as indicative.
- AdSense revenue figures are niche/geo-dependent estimates, not guarantees; Indian hyperlocal traffic is low-RPM.
- The ~3–5.5 min/train closure figure is a UK-observation analogue; the India-specific quantification (gates close every 10–15 min, open once/twice an hour, motorists wait ~25×/day) is from local Bolarum press (The Hans India, 3 Dec 2024), not an audited dataset.
