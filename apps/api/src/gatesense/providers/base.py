"""Live-train-status provider abstraction.

Every concrete source (mock, unofficial RapidAPI, NTES scraper) implements the
same interface so the poller and the rest of the app never depend on which
source is configured. See claude.md §2 (data-source landscape) for why the
source must stay swappable and fragile.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


@dataclass
class LiveStatus:
    train_number: str
    observed_at: datetime  # tz-aware UTC — when this observation was taken
    last_station: str | None
    delay_min: int
    next_station: str | None
    eta_next: datetime | None
    source: str  # 'mock'|'rapidapi'|'scrape'|'crowd'


class LiveStatusProvider(ABC):
    @abstractmethod
    async def train_status(self, train_number: str) -> LiveStatus | None:
        """Current running status for a single train, or None if unavailable."""
        ...

    async def live_station(self, station_code: str, window_hours: int) -> list[LiveStatus]:
        """Trains expected at a station in the next ``window_hours``.

        Optional: providers that only expose per-train lookups leave this
        raising NotImplementedError.
        """
        raise NotImplementedError(f"{type(self).__name__} does not implement live_station()")
