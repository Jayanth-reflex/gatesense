"""Generate a synthetic test clip that exercises the phone-CV state machine:

  t=0..2s   idle (background settles)
  t=2s      a dark boom bar sweeps down across roi_boom  -> DOWN
  t=6..10s  a bright block strobes through roi_track      -> TRAIN_PASS
  t=13s     the boom bar sweeps back up                   -> UP

Run: python make_test_clip.py  (writes test_clip.mp4). The ROIs printed here match
config.yaml.example so a --dry-run against this clip emits DOWN, TRAIN_PASS, UP.
"""

from __future__ import annotations

import cv2
import numpy as np

W, H, FPS, SECONDS = 640, 360, 20, 18
ROI_BOOM = (220, 120, 200, 40)
ROI_TRACK = (0, 180, 640, 120)


def main() -> None:
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    out = cv2.VideoWriter("test_clip.mp4", fourcc, FPS, (W, H))
    total = FPS * SECONDS

    for i in range(total):
        t = i / FPS
        frame = np.full((H, W, 3), 60, dtype=np.uint8)  # flat grey background
        # subtle static texture so MOG2 has a stable model
        frame[::40, :] = 55

        boom_down = t >= 2.0 and t < 13.0
        # Boom bar: occupies roi_boom while down. Sweep quickly for realism.
        if boom_down:
            bx, by, bw, bh = ROI_BOOM
            frame[by : by + bh, bx : bx + bw] = 15  # dark bar fills the boom ROI

        # Train: a long bright block sweeping through roi_track between 6 and 11.5s.
        # Wide enough (400 px of a 640 px ROI) to clear train_motion_threshold.
        if 6.0 <= t <= 11.5:
            tx, ty, tw, th = ROI_TRACK
            block_w = 400
            span = tw + block_w
            pos = int(((t - 6.0) / 5.5) * span) - block_w
            x0 = max(tx, tx + pos)
            x1 = min(tx + tw, tx + pos + block_w)
            if x1 > x0:
                frame[ty : ty + th, x0:x1] = 235

        out.write(frame)

    out.release()
    print("wrote test_clip.mp4")
    print(f"roi_boom  = {list(ROI_BOOM)}")
    print(f"roi_track = {list(ROI_TRACK)}")


if __name__ == "__main__":
    main()
