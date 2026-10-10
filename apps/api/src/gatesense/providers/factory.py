"""Select a LiveStatusProvider from settings (claude.md §8 tech stack)."""

from gatesense.config import Settings
from gatesense.providers.base import LiveStatusProvider
from gatesense.providers.mock import MockLiveStatusProvider
from gatesense.providers.ntes import NtesScraperProvider
from gatesense.providers.rapidapi import RapidApiLiveStatusProvider


def get_provider(settings: Settings) -> LiveStatusProvider:
    kind = settings.live_status_provider
    if kind == "mock":
        return MockLiveStatusProvider()
    if kind == "rapidapi":
        missing = [
            name
            for name, value in (
                ("RAPIDAPI_KEY", settings.rapidapi_key),
                ("RAPIDAPI_HOST", settings.rapidapi_host),
            )
            if not value
        ]
        if missing:
            raise RuntimeError(
                "live_status_provider='rapidapi' requires the following env var(s) to be set: "
                + ", ".join(missing)
            )
        # Narrowed to str by the missing-check above.
        return RapidApiLiveStatusProvider(settings.rapidapi_key, settings.rapidapi_host)  # type: ignore[arg-type]
    if kind == "ntes":
        return NtesScraperProvider()
    raise RuntimeError(f"unknown live_status_provider: {kind!r}")
