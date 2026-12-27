# Bolarum gate tracker

Tells people near Bolarum station, Hyderabad, whether the railway gate (LC-250) is
likely to be shut, when that will change, and how it will be when they get there.

**Live: https://bolarum-gate.vercel.app** (English, Telugu and Hindi)

It uses live train times and past delays from [RailRadar](https://railradar.in), plus
reports from people at the gate. Times are guesses. Goods trains are in no public
data, so always look at the gate. Not part of Indian Railways.

## Run

Needs [uv](https://docs.astral.sh/uv/).

```bash
cd tracker
uv sync
RAILRADAR_KEY=your-key uv run uvicorn tracker.main:app   # http://localhost:8000
uv run pytest
```

Settings, hosting, how it works and what is not yet proven: [`tracker/README.md`](tracker/README.md).
Every push to `main` redeploys the live site.

## What is in this repository

| Path | What it is |
|---|---|
| `tracker/` | The live gate tracker |
| `apps/`, `firmware/`, `sensors/`, `infra/`, `scripts/`, `data/`, `claude.md`, `Makefile`, `docker-compose*.yml`, `.env.example` | The older GateSense app. Not in use, and the tracker needs none of it. See [`apps/README.md`](apps/README.md) |

## License & credits

Code: MIT. Train data: RailRadar. The page font is Geist, under
[its own license](tracker/tracker/static/geist-LICENSE.txt). Credits for the older
app are in [`apps/README.md`](apps/README.md).
