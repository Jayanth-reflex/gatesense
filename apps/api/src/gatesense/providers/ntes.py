"""Placeholder for a self-hosted NTES "Live Station" scraper.

Interface-conformant stub only. Scraping NTES is fragile (captcha, rate-limits,
markup drift) and legally grey; it is deliberately unimplemented until there is
a reason to take that on. See claude.md §2 data-source table.
"""

from gatesense.providers.base import LiveStatus, LiveStatusProvider

_MSG = "NTES scraper not implemented; see claude.md data-source table for the scraping approach"


class NtesScraperProvider(LiveStatusProvider):
    async def train_status(self, train_number: str) -> LiveStatus | None:
        raise NotImplementedError(_MSG)

    async def live_station(self, station_code: str, window_hours: int) -> list[LiveStatus]:
        raise NotImplementedError(_MSG)
