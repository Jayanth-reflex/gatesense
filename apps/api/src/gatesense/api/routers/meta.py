from fastapi import APIRouter

from gatesense.config import get_settings

router = APIRouter(prefix="/api/v1", tags=["meta"])


def _telegram_handle(settings) -> str | None:
    """Public handle for the web app's t.me link: the bot (so /start can
    self-subscribe), else the broadcast channel when it is a public @handle
    rather than a numeric chat id."""
    for value in (settings.telegram_bot_username, settings.telegram_channel):
        handle = (value or "").strip().lstrip("@")
        if handle and not handle.lstrip("-").isdigit():
            return handle
    return None


@router.get("/config")
async def public_config() -> dict:
    """Frontend bootstrap: only public-safe values (never the VAPID private key
    or the Telegram bot token)."""
    s = get_settings()
    return {
        "vapid_public_key": s.vapid_public_key,
        "primary_gate_id": s.primary_gate_id,
        "station_code": s.station_code,
        "telegram_bot": _telegram_handle(s),
    }
