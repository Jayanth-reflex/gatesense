"""Unofficial IRCTC/RapidAPI live-status provider (claude.md §4(a)).

Wraps a third-party ``liveTrainStatus`` endpoint. The provider is explicitly
non-official and its uptime is out of our control, so every failure degrades to
None (the poller simply writes nothing) rather than raising.
"""

import logging
from datetime import datetime, timezone

import httpx

from gatesense.providers.base import LiveStatus, LiveStatusProvider

logger = logging.getLogger(__name__)

_TIMEOUT_S = 15.0


def _parse_delay(raw: object) -> int:
    try:
        return int(raw or 0)  # handles None/"" -> 0
    except (TypeError, ValueError):
        return 0


class RapidApiLiveStatusProvider(LiveStatusProvider):
    def __init__(self, key: str, host: str) -> None:
        self._key = key
        self._host = host

    @property
    def _headers(self) -> dict[str, str]:
        return {"X-RapidAPI-Key": self._key, "X-RapidAPI-Host": self._host}

    async def train_status(self, train_number: str) -> LiveStatus | None:
        url = f"https://{self._host}/api/v1/liveTrainStatus"
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
                resp = await client.get(
                    url,
                    params={"trainNo": train_number, "startDay": "0"},
                    headers=self._headers,
                )
                resp.raise_for_status()
                payload = resp.json()
        except (httpx.HTTPError, ValueError) as exc:  # network, timeout, non-2xx, bad JSON
            logger.warning("rapidapi live status failed for train %s: %s", train_number, exc)
            return None

        data = payload.get("data") or {}
        return LiveStatus(
            train_number=train_number,
            observed_at=datetime.now(timezone.utc),
            last_station=data.get("current_station"),
            delay_min=_parse_delay(data.get("delay")),
            next_station=data.get("upcoming_station"),
            eta_next=None,
            source="rapidapi",
        )
