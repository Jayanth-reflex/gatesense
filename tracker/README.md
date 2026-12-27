# Bolarum gate tracker

Forecasts when the railway gate at Bolarum (LC-250) will shut, from live train
data and people's reports. It replaces the older app in this repository and
shares no code with it.

Live: https://bolarum-gate.vercel.app

First design (the page has been rebuilt since): https://claude.ai/artifact/J2D9pKuX58Wud8EfGJHrAW

## Run

```bash
uv sync
RAILRADAR_KEY=your-key uv run uvicorn tracker.main:app   # http://localhost:8000
uv run pytest
```

Get a key at https://railradar.in. Without one the app still takes reports, but
says "We can't tell" and shows no live trains. It never falls back to made-up data.

| Variable | Default | Meaning |
|---|---|---|
| `RAILRADAR_KEY` | none | Train feed key |
| `FEED_INTERVAL_S` | 300, or 600 on Vercel | Shortest gap between feed requests |
| `FEED_MONTHLY_LIMIT` | 500 | Requests allowed per month. 500 is the free plan; set 30000 for the ₹999 plan |
| `STATION` | BMO | Station code |
| `DATA_DIR` | data | Database and push key. Back this up: losing the push key ends every alert subscription |
| `PUSH_CONTACT` | mailto:admin@example.com | Contact sent to push services. Set your own |
| `FORWARDED_ALLOW_IPS` | 127.0.0.1 | Address of your reverse proxy. If wrong, all visitors look like one person and share one report limit |

The page has four views, in English, Telugu and Hindi:

- Gate now: the likely state of the gate, when it is likely to change, an answer for
  when you will reach it, the next 2 hours, and buttons to report it shut or open.
- My trip: how often the gate is shut around a chosen time, on each day of the week.
- Trains: what is coming, and every train with its usual delay.
- Questions: ten common questions answered from the past data.

It links to the gate in Google Maps, and is light or dark as the device is until the
visitor picks. The browser remembers the language, the theme and the chosen times.
The layout follows Vercel's [Web Interface Guidelines](https://github.com/vercel-labs/web-interface-guidelines).

The feed is called only while someone has the page open or has alerts on.
Requests are released day by day (about 16 a day on the free plan, unused ones
carry over within the month), so one busy day cannot use up the month. When they
run out the page says "We can't tell" until the next day. The timetable is read once
a week.

Run one worker only. Browser alerts need HTTPS (or localhost).

## On Vercel (free Hobby plan)

`vercel.json` and `[tool.vercel]` in `pyproject.toml` set it up. The project needs
root directory `tracker`, a private Blob store connected to it (this sets
`BLOB_READ_WRITE_TOKEN`), and `RAILRADAR_KEY` for Production.

- The database is kept as one file in Blob, because there is no disk. The app
  stops at 1,000 saves a month, since passing 2,000 locks Blob for 30 days.
- Vercel keeps a copy of each answer for 15 seconds (10 minutes for the analytics), so
  many visitors at once cost about the same as one. Each report is still one save.
- Browser alerts are off and hidden: nothing runs there between visits.
- To change the RailRadar key: Project Settings, Environment Variables, edit
  `RAILRADAR_KEY`, then redeploy.
- Every push to `main` redeploys the live site.

## How it works

- `gate.py`: forecast and status rules, no I/O. Start here.
- `feed.py`: RailRadar client.
- `blob.py`: saves the database to Vercel Blob, for hosting without a disk.
- `seed.json`: past average delay of each train and the boards saved on 2026-12-26 and 27,
  loaded once into a new or older database.
- `store.py`: SQLite, plus what is learned from past runs and reports.
- `alerts.py`: browser push.
- `main.py`: web server. `static/` is the page.

## Past data

RailRadar gives each train's past average delay at each stop. The tracker keeps it
for 30 days and renews it with requests the live board can spare. For a train
without live data, half of that average is added to the timetable, until five of
its own runs have been seen. On 2026-12-26 this cut the mean error of 44 trains
from 36 to 23 minutes, and on 11 other trains the next morning from 25 to 14.

## Checked so far

- On 2026-12-26 and 27, 50 of the 58 trains that ran were seen live. Trains that have
  not left their first station have no live data, so they count as timetable only. Most
  go live in the last hour: 20 of 22 were live under 15 minutes away, 23 of 51 at 1 to 2 hours.
- By 2026-12-27, live forecasts were typically 8 minutes off (12 of 15 within 10
  minutes) and others 10 minutes off (9 of 18). The Questions view shows the current figures.
- `runDays` is the day a train leaves its first station. Overnight trains land on the right day.

## Not yet proven

- How long the forecast windows should be: 5 minutes either way for live trains and
  10 for others. The figures above are from few trains, and are wider than that for many.
- The starting guesses: shut 3 minutes before a train arrives, open 2 minutes
  after it leaves. Ten "it just shut" or "it just opened" reports replace each.
- The Telugu and Hindi text needs a check by a native reader.
- Goods trains are not in any feed. Only reports show them until a camera is added.
