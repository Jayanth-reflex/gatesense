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

## License & credits

Code: MIT. Train data: RailRadar. The page font is Geist, under
[its own license](tracker/tracker/static/geist-LICENSE.txt).

The older GateSense app was removed on 2026-12-27. Its last version is at commit
[`eec3630`](https://github.com/Jayanth-reflex/gatesense/tree/eec363049ebdaf660f6c156d6c9c12e971453ac1).
