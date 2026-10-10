# GateSense phone-CV sensor

A near-zero-cost alternative to the ESP32: point an **old phone** or webcam at the
gate boom and let OpenCV frame-differencing detect when it goes down/up and when a
train passes. Emits the same `DOWN` / `UP` / `TRAIN_PASS` events as the ESP32, over
the HTTPS webhook. **Events only — never video** (claude.md §6).

## Quick start (laptop / desktop)

```bash
cd sensors/phone-cv
uv sync
cp config.yaml.example config.yaml       # then edit ROIs + device_token

# Try it against a generated test clip first:
uv run python make_test_clip.py
uv run python gate_watch.py --config config.yaml --source test_clip.mp4 --dry-run --duration 20
# -> prints DOWN, then TRAIN_PASS, then UP

# Live camera with a debug window to tune ROIs:
uv run python gate_watch.py --config config.yaml --display
```

## Mint a device token

```bash
cd ../../apps/api
uv run python -m gatesense.scripts.mint_device_token --device-id phone-cv-lc250 --kind phone
```

Paste the raw token into `backend.device_token` in `config.yaml`. It is sent as the
`X-Device-Token` header on every POST.

## Calibration

Run with `--display`. Two rectangles overlay the frame:

- **yellow `roi_boom`** — position it over the boom's *lowered* resting place, so it
  fills with the dark boom when the gate is down.
- **orange `roi_track`** — cover the stretch of rail where a train appears.

Watch the `occ` (boom) and `track` numbers in the overlay: adjust
`boom_occupancy_on/off` so the boom crossing cleanly flips the reading, and
`train_motion_threshold` so a train trips it but road traffic does not.

## Running on an old Android phone (Termux)

```bash
pkg update && pkg install python opencv-python
pip install httpx pyyaml numpy
python gate_watch.py --config config.yaml
```

Notes:
- Keep the phone **plugged in** and the screen off; disable auto-sleep. Streaming
  camera + CV is warm work — ventilate it and avoid direct sun on the device.
- A stable mount with a clear, fixed view of the boom is essential; any camera
  shake shows up as false motion.
- Phone devices report `last_seen` from their events (there is no separate
  heartbeat webhook); if the gate is quiet for a long time the backend's watchdog
  may mark it stale until the next event.

## Privacy & legal

Mount on **your own property**; do not attach to railway infrastructure (Railways
Act §147 trespass). All processing is on-device; only `DOWN`/`UP`/`TRAIN_PASS`
events leave the device, never imagery.
