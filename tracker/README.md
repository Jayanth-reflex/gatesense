# Bolarum gate tracker

Forecasts when the railway gate at Bolarum (LC-250) will shut, from live train
data and people's reports.

Live: https://bolarum-gate.vercel.app

First design (the page has been rebuilt since): https://claude.ai/artifact/J2D9pKuX58Wud8EfGJHrAW

## Run

```bash
uv sync
docker run -d -p 5432:5432 -e POSTGRES_PASSWORD=postgres postgres:17
export POSTGRES_URL=postgresql://postgres:postgres@localhost:5432/postgres
RAILRADAR_KEY=your-key uv run uvicorn tracker.main:app   # http://localhost:8000
uv run pytest
```

Get a key at https://railradar.in. Without one the app still takes reports, but
says "We can't tell" and shows no live trains. It never falls back to made-up data.

| Variable | Default | Meaning |
|---|---|---|
| `POSTGRES_URL` | none, required | Postgres database. Tables are made on first start |
| `RAILRADAR_KEY` | none | Train feed key |
| `RAILRADAR_KEY_2`, `RAILRADAR_KEY_3` | none | More train feed keys. The one with the most requests left goes first, the next one is used as soon as it is refused or over its limit |
| `FEED_INTERVAL_S` | 300, or 600 on Vercel | Shortest gap between feed requests. 300 while over 50 of the requests released so far are unused |
| `STATION` | BMO | Station code |
| `DATA_DIR` | data | Push key. Back this up: losing it ends every alert subscription |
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
RailRadar says with every answer how many requests a key has left, and the tracker goes by
that, also after a change of plan. Requests are released day by day (about 16 a day for each
free key, unused ones carry over within its month), so one busy day cannot use up the month.
When they run out the page says "We can't tell" until the next day. A key's month does not
begin on the 1st: on 2 January 2027 both keys were used up, mostly by requests of December. With every
key used up, the tracker asks once an hour whether a new month has begun. The reason of the last
failure is in the table `meta`, under `last_failure`. The timetable is read once a week.

Run one worker only. Browser alerts need HTTPS (or localhost).

## On Vercel (free Hobby plan)

`vercel.json` and `[tool.vercel]` in `pyproject.toml` set it up. The project needs
root directory `tracker`, a free Supabase database connected to it from the
[Vercel Marketplace](https://vercel.com/marketplace/supabase) (this sets `POSTGRES_URL`),
and `RAILRADAR_KEY` for Production.

- Supabase pauses a free database after about a week without use. A daily request, set in
  `vercel.json`, is there to prevent that. If it is paused anyway, restore it in Supabase.
- Only the server can read the tables. Supabase's public web API is shut out of them.
- Vercel keeps a copy of each answer for 15 seconds (1 hour for the analytics), so
  many visitors at once cost about the same as one.
- Browser alerts are off and hidden: nothing runs there between visits.
- To change the RailRadar key: Project Settings, Environment Variables, edit
  `RAILRADAR_KEY`, then redeploy.
- Every push to `main` redeploys the live site, unless the database cannot be reached (`check_database.py`).

## How it works

- `gate.py`: forecast and status rules, no I/O. Start here.
- `feed.py`: RailRadar client.
- `seed.json`: past average delay of each train and the boards saved on 2026-12-26 and 27,
  loaded once into a new or older database.
- `record.py`: which past runs to save each day, the weather, and the patterns in them.
- `store.py`: Postgres, plus what is learned from past runs and reports.
- `alerts.py`: browser push.
- `main.py`: web server. `static/` is the page.

## Past data

RailRadar gives each train's past average delay at each stop. The tracker keeps it
for 90 days and renews it with requests the live board can spare. It is used to:

- add the time a moving train usually still loses or makes up before Bolarum. RailRadar's
  board only adds the delay at the last station to the timetable. Closer than an hour
  this counts less, and at the station not at all.
- add the full average delay to a train that has not started, and never expect it sooner
  than its journey from the first station takes.

The gate is about 250 m south of the station. A northbound train is off it when it
arrives, a southbound one only when it leaves, so the two shut it for different times.

## Daily recording and patterns

RailRadar forgets a run after 30 days, so once a day (02:00 IST, `/api/record`) the tracker saves
real past runs in `past_runs`, one request each. It uses the requests visitors did not need, at
most 25 a day for each key, and keeps 52 back: one day's release and 20 more. Trains that people
reported on come first. After three failures in a row it stops for the day. It picks days with the fewest runs first, then trains with the
fewest, so missed days fill up by themselves. Trains that pass without stopping get the average
delay of the stops on either side. Rain comes from [Open-Meteo](https://open-meteo.com/) (`days`), holidays
from the list in `record.py`, which needs the next year added each December.

Loaded once by hand on 2026-12-31: 258 runs of December 2026 from RailRadar, and 338 of September
2024 from [Chowdhury et al., IIT Kharagpur](https://github.com/KoyenaChowdhury/RSTGCN). In the 2024
data a delay of 0 may also mean that none was recorded.

The Questions page shows how often trains were over 15 minutes later than their own normal, by
weekday, holiday, rain and day. It calls a difference real only if it holds from day to day, on at
least 8 days with 5 or more runs.

## Fewer RailRadar requests

- One station board covers every train of the next 8 hours. Its answer is saved and shared by all visitors.
- Servers agree in the database on who asks, before asking, so the same answer is never paid for twice.
- The page asks only on the two views that show live trains, and stops after 30 minutes without a touch.
- Reports are checked by the daily recording, and a saved run is never asked for again.
- Past averages are renewed every 90 days instead of 30.
- RailRadar has no request that returns several past runs at once.

## How likely the gate is shut

`chance` in `/api/state` is how likely the gate is shut in each of the next 60 minutes. It
spreads each train's arrival by how wrong forecasts were for past trains as far away
(`ERRORS_LIVE` and `ERRORS_TIMETABLE` in `gate.py`), then adds up all trains.

These tables, the stop lengths and the figures below come from the real station times of
205 past runs (`/v1/trains/{number}/live?date=`, which goes back 30 days).

## Checked so far

- On 2026-12-26 and 27, 50 of the 58 trains that ran were seen live. Trains that have
  not left their first station have no live data, so they count as timetable only. Most
  go live in the last hour: 20 of 22 were live under 15 minutes away, 23 of 51 at 1 to 2 hours.
- Mean error of the arrival time, on the 205 past runs, before and after the change of 2026-12-31.
  Moving trains: 30 to 60 minutes ahead 14 to 11 minutes, 1 to 2 hours 19 to 13, over 2 hours
  31 to 23. Under 30 minutes it stayed at about 9, with half within 4. Not started: 19 to 15.
- A plain shut or open for a given minute is wrong too often to trust, so the page gives a
  chance. Tested on days left out of the tables, for a moving train up to 15 minutes ahead,
  its squared error is 24% below always saying the average. The old yes or no was 27% above.
- `runDays` is the day a train leaves its first station. Overnight trains land on the right day.

## Not yet proven

- When the gate itself moves. The figures above are about trains. The starting guesses: shut
  3 minutes before a train arrives, open 1 minute after it is off the gate. For each "it just
  shut" or "it just opened" report, the daily recording looks up when that train really came.
  Reports of one train count as one. The guess counts as five, so it gives way as reports come in.
- People who share one mobile address count as one person, so two of them cannot confirm "open".
- Trains that pass without stopping have no recorded time at Bolarum, so they could not be checked.
- The Telugu and Hindi text needs a check by a native reader.
- Goods trains are not in any feed. Only reports show them until a camera is added.
