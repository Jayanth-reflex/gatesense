# Bolarum gate tracker

Forecasts when the railway gate at Bolarum (LC-250) will shut, from live train
data and people's reports. It replaces the older app in this repository and
shares no code with it.

Design: https://claude.ai/artifact/J2D9pKuX58Wud8EfGJHrAW

## Run

```bash
uv sync
RAILRADAR_KEY=your-key uv run uvicorn tracker.main:app   # http://localhost:8000
uv run pytest
```

Get a key at https://railradar.in. Without one the app still takes reports, but
says "Not sure" and shows no trains. It never falls back to made-up data.

| Variable | Default | Meaning |
|---|---|---|
| `RAILRADAR_KEY` | none | Train feed key |
| `FEED_INTERVAL_S` | 300 | Shortest gap between feed requests |
| `FEED_MONTHLY_LIMIT` | 500 | Requests allowed per month. 500 is the free plan; set 30000 for the ₹999 plan |
| `STATION` | BMO | Station code |
| `DATA_DIR` | data | Database and push key. Back this up: losing the push key ends every alert subscription |
| `PUSH_CONTACT` | mailto:admin@example.com | Contact sent to push services. Set your own |
| `FORWARDED_ALLOW_IPS` | 127.0.0.1 | Address of your reverse proxy. If wrong, all visitors look like one person and share one report limit |

The feed is called only while someone has the page open or has alerts on. The
free plan covers about 40 hours of that a month at the default interval.

Run one worker only. Browser alerts need HTTPS (or localhost).

## How it works

- `gate.py`: forecast and status rules, no I/O. Start here.
- `feed.py`: RailRadar client.
- `store.py`: SQLite, plus what is learned from past runs and reports.
- `alerts.py`: browser push.
- `main.py`: web server. `static/` is the page.

## Not yet proven

- RailRadar's live coverage at Bolarum across a full day. The client reads the
  real responses correctly (checked 2026-12-26). Trains that have not left their
  first station have no live data, so they count as timetable only.
- The starting guesses: shut 3 minutes before a train arrives, open 2 minutes
  after it leaves. Ten "it just shut" or "it just opened" reports replace each.
- `runDays` is read as the day a train leaves its first station.
- The Telugu and Hindi text needs a check by a native reader.
- Goods trains are not in any feed. Only reports show them until a camera is added.
