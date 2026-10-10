"""GateSense phone-CV sensor (milestone M8 alternative).

Watches the gate boom through any camera using OpenCV background-subtraction on a
fixed ROI, and POSTs DOWN / UP / TRAIN_PASS events to the backend webhook. It
transmits events only — never frames or video — so it is privacy-preserving and
cheap on bandwidth (claude.md §6).

Runs on a laptop, or on an old Android phone via Termux (see README).
"""

from __future__ import annotations

import argparse
import signal
import sys
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone

import cv2
import httpx
import numpy as np
import yaml

_running = True


def _stop(*_a):
    global _running
    _running = False


@dataclass
class Config:
    source: object
    roi_boom: tuple[int, int, int, int]
    roi_track: tuple[int, int, int, int]
    boom_occupancy_on: float
    boom_occupancy_off: float
    hold_seconds: float
    train_motion_threshold: float
    train_hold_seconds: float
    backend_url: str
    device_id: str
    device_token: str
    gate_id: str
    fps_limit: int
    mog2_history: int
    warmup_frames: int
    learning_rate: float

    @classmethod
    def load(cls, path: str) -> "Config":
        with open(path) as f:
            d = yaml.safe_load(f)
        b = d["backend"]
        return cls(
            source=d["source"],
            roi_boom=tuple(d["roi_boom"]),
            roi_track=tuple(d["roi_track"]),
            boom_occupancy_on=float(d["boom_occupancy_on"]),
            boom_occupancy_off=float(d["boom_occupancy_off"]),
            hold_seconds=float(d["hold_seconds"]),
            train_motion_threshold=float(d["train_motion_threshold"]),
            train_hold_seconds=float(d["train_hold_seconds"]),
            backend_url=b["url"],
            device_id=b["device_id"],
            device_token=b["device_token"],
            gate_id=b["gate_id"],
            fps_limit=int(d.get("fps_limit", 4)),
            mog2_history=int(d.get("mog2_history", 500)),
            warmup_frames=int(d.get("warmup_frames", 8)),
            learning_rate=float(d.get("learning_rate", 0.001)),
        )


def _occupancy(fgmask: np.ndarray, roi: tuple[int, int, int, int]) -> float:
    x, y, w, h = roi
    patch = fgmask[y : y + h, x : x + w]
    if patch.size == 0:
        return 0.0
    # MOG2 marks shadows as 127; count only hard foreground (255).
    return float(np.count_nonzero(patch == 255)) / patch.size


class EventSender:
    """POSTs events with a retry queue so network blips never drop an event."""

    def __init__(self, cfg: Config, dry_run: bool):
        self.cfg = cfg
        self.dry_run = dry_run
        self.queue: deque[dict] = deque()
        self.client = None if dry_run else httpx.Client(timeout=5.0)
        self._next_retry = 0.0
        self._backoff = 1.0

    def emit(self, event: str, confidence: float = 0.8) -> None:
        payload = {
            "device_id": self.cfg.device_id,
            "gate_id": self.cfg.gate_id,
            "event": event,
            "ts": datetime.now(timezone.utc).isoformat(),
            "confidence": confidence,
        }
        print(f"[event] {event} @ {payload['ts']}", flush=True)
        if self.dry_run:
            return
        self.queue.append(payload)
        self.flush()

    def flush(self) -> None:
        if self.dry_run or not self.queue:
            return
        now = time.monotonic()
        if now < self._next_retry:
            return
        payload = self.queue[0]
        try:
            r = self.client.post(
                self.cfg.backend_url,
                json=payload,
                headers={"X-Device-Token": self.cfg.device_token},
            )
            if r.status_code == 200:
                self.queue.popleft()
                self._backoff = 1.0
            else:
                print(f"[warn] backend {r.status_code}; will retry", flush=True)
                self._defer()
        except httpx.HTTPError as exc:
            print(f"[warn] post failed ({exc}); will retry", flush=True)
            self._defer()

    def _defer(self) -> None:
        self._next_retry = time.monotonic() + self._backoff
        self._backoff = min(self._backoff * 2, 30.0)

    def close(self) -> None:
        if self.client:
            self.client.close()


class BoomState:
    """Hysteresis + hold debounce for the boom occupancy signal."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.down = False
        self._candidate = False
        self._since = time.monotonic()

    def update(self, occ: float, now: float) -> str | None:
        raw = self.down
        if occ >= self.cfg.boom_occupancy_on:
            raw = True
        elif occ <= self.cfg.boom_occupancy_off:
            raw = False
        if raw != self._candidate:
            self._candidate = raw
            self._since = now
        if self._candidate != self.down and (now - self._since) >= self.cfg.hold_seconds:
            self.down = self._candidate
            return "DOWN" if self.down else "UP"
        return None


def run(cfg: Config, dry_run: bool, display: bool, duration: float | None) -> int:
    cap = cv2.VideoCapture(cfg.source)
    if not cap.isOpened():
        print(f"[error] cannot open source {cfg.source!r}", file=sys.stderr)
        return 2

    bg = cv2.createBackgroundSubtractorMOG2(
        history=cfg.mog2_history, detectShadows=True
    )
    sender = EventSender(cfg, dry_run)
    boom = BoomState(cfg)
    train_latched = False
    train_since: float | None = None

    # A file plays back faster than real-time, so wall-clock throttling would skip
    # almost every frame and hold timers would never elapse. For files we drive
    # both the frame cadence and the state-machine clock from the VIDEO time; for a
    # live camera we use the wall clock.
    frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
    video_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    is_file = frame_count > 0
    frame_interval = 1.0 / max(1, cfg.fps_limit)
    start = time.monotonic()
    last_vtime = -1e9
    frame_idx = 0
    processed = 0

    def clock() -> float:
        if is_file:
            return frame_idx / video_fps
        return time.monotonic()

    try:
        while _running:
            ok, frame = cap.read()
            if not ok:
                break  # end of file
            frame_idx += 1
            now = clock()
            if now - last_vtime < frame_interval:
                continue
            last_vtime = now
            processed += 1

            # Warm up on the empty scene (auto rate builds the boom-up background),
            # then switch to a very low rate so a lowered boom persists as
            # foreground for the whole closure instead of being absorbed.
            rate = -1 if processed <= cfg.warmup_frames else cfg.learning_rate
            fg = bg.apply(frame, learningRate=rate)
            boom_occ = _occupancy(fg, cfg.roi_boom)
            track_occ = _occupancy(fg, cfg.roi_track)

            transition = boom.update(boom_occ, now)
            if transition == "DOWN":
                sender.emit("DOWN", 0.8)
                train_latched = False
                train_since = None
            elif transition == "UP":
                sender.emit("UP", 0.8)
                train_latched = False
                train_since = None

            # Train detection only while the boom is down; sustained motion latches
            # a single TRAIN_PASS per closure.
            if boom.down and not train_latched:
                if track_occ >= cfg.train_motion_threshold:
                    train_since = train_since or now
                    if (now - train_since) >= cfg.train_hold_seconds:
                        sender.emit("TRAIN_PASS", 0.75)
                        train_latched = True
                else:
                    train_since = None

            sender.flush()

            if display:
                _draw(frame, cfg, boom.down, boom_occ, track_occ)
                cv2.imshow("GateSense phone-cv", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break

            elapsed = now if is_file else (now - start)
            if duration is not None and elapsed >= duration:
                break
    finally:
        cap.release()
        if display:
            cv2.destroyAllWindows()
        sender.close()
    return 0


def _draw(frame, cfg: Config, down: bool, bo: float, to: float) -> None:
    for roi, colour in ((cfg.roi_boom, (0, 255, 255)), (cfg.roi_track, (255, 128, 0))):
        x, y, w, h = roi
        cv2.rectangle(frame, (x, y), (x + w, y + h), colour, 2)
    label = f"boom={'DOWN' if down else 'UP'} occ={bo:.2f} track={to:.2f}"
    cv2.putText(frame, label, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)


def main() -> None:
    parser = argparse.ArgumentParser(description="GateSense phone-CV gate sensor")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--source", default=None, help="override config source")
    parser.add_argument("--dry-run", action="store_true", help="print events, don't POST")
    parser.add_argument("--display", action="store_true", help="show debug window")
    parser.add_argument("--duration", type=float, default=None, help="stop after N seconds")
    parser.add_argument("--heartbeat", action="store_true", help="reserved; no-op")
    args = parser.parse_args()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    cfg = Config.load(args.config)
    if args.source is not None:
        cfg.source = int(args.source) if args.source.isdigit() else args.source

    sys.exit(run(cfg, args.dry_run, args.display, args.duration))


if __name__ == "__main__":
    main()
