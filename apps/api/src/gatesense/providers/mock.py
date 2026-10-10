"""Deterministic, seedable live-status provider for development and tests.

``delay_min`` is a pure function of (train_number, timestamp): a stable hash of
the train number seeds a base delay, IST peak hours inflate it, and a daily
~15% slice of trains gets an extra "bad day" penalty that rotates by date.
Same (train, ts) in => same delay out, which the poller/prediction tests rely on.
"""

import hashlib
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from gatesense.providers.base import LiveStatus, LiveStatusProvider

_IST = ZoneInfo("Asia/Kolkata")


def _stable_int(*parts: str) -> int:
    """Process-independent hash (unlike builtin hash(), which is salted)."""
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


class MockLiveStatusProvider(LiveStatusProvider):
    def __init__(self, now_fn: Callable[[], datetime] | None = None) -> None:
        # Inject now_fn to make train_status reproducible in tests.
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def compute_delay(train_number: str, ts: datetime) -> int:
        """Pure delay model — identical output for identical (train, ts)."""
        ist = ts.astimezone(_IST)
        delay = _stable_int(train_number) % 13  # base 0..12 min
        if 8 <= ist.hour <= 10 or 17 <= ist.hour <= 20:  # morning + evening peaks
            delay = int(delay * 1.8)
        date_iso = ist.date().isoformat()
        if _stable_int(train_number, date_iso, "badday") % 100 < 15:  # ~15% each day
            delay += 10 + _stable_int(train_number, date_iso, "offset") % 11  # +10..20 min
        return delay

    async def train_status(self, train_number: str) -> LiveStatus | None:
        ts = self._now_fn()
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        delay = self.compute_delay(train_number, ts)
        last_station = "BOZ" if _stable_int(train_number, "dir") % 2 == 0 else "GDPL"
        run_s = 120 + _stable_int(train_number, "run") % 121  # 120..240s to BMO
        return LiveStatus(
            train_number=train_number,
            observed_at=ts,
            last_station=last_station,
            delay_min=delay,
            next_station="BMO",
            eta_next=ts + timedelta(seconds=run_s + delay * 60),
            source="mock",
        )
