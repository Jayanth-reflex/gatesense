from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


def _env_files() -> tuple[str, ...]:
    """The project keeps one ``.env`` at the repo root, but in dev the API runs
    from ``apps/api``. Load every ``.env`` from the working directory up to two
    levels above it; the nearest one is listed last so it wins."""
    cwd = Path.cwd()
    candidates = (cwd.parent.parent / ".env", cwd.parent / ".env", cwd / ".env")
    return tuple(str(f) for f in candidates if f.is_file())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_env_files(), env_file_encoding="utf-8", extra="ignore"
    )

    # Core
    database_url: str = "postgresql+asyncpg://gatesense:gatesense@localhost:5432/gatesense"
    redis_url: str | None = None
    timezone: str = "Asia/Kolkata"

    # Target gate/station
    station_code: str = "BMO"
    primary_gate_id: str = "LC-250"

    # Live status provider
    live_status_provider: Literal["mock", "rapidapi", "ntes"] = "mock"
    rapidapi_key: str | None = None
    rapidapi_host: str | None = None
    poll_interval_s: int = 180
    poll_window_hours: int = 3

    # MQTT
    mqtt_enabled: bool = True
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_user: str | None = None
    mqtt_password: str | None = None
    mqtt_topic_prefix: str = "gatesense"
    # Dev only: accept events from devices that have no minted token. Leave false
    # anywhere the broker is reachable by anyone but your own sensors.
    mqtt_allow_unregistered: bool = False

    # Web push (VAPID)
    vapid_public_key: str | None = None
    vapid_private_key: str | None = None
    # Contact address sent to browser push services with every message.
    vapid_subject: str = "mailto:you@example.com"

    # Telegram
    telegram_bot_token: str | None = None
    telegram_bot_username: str | None = None  # public @handle, for the web deep-link
    telegram_channel: str | None = None

    # Prediction defaults
    default_gate_lead_s: int = 180
    default_run_time_s: int = 180
    default_p50_duration_s: int = 300
    default_p90_duration_s: int = 540
    merge_gap_s: int = 120
    live_delay_fresh_s: int = 600  # delay observation younger than this => MEDIUM confidence

    # Notifications
    notify_lead_s: int = 300
    notifier_interval_s: int = 60

    # Crowd reports
    crowd_report_ttl_s: int = 900
    crowd_report_min_confirms: int = 2
    rate_limit_per_device_s: int = 90
    # Confirms must come from distinct client IPs as well as distinct devices, so
    # one actor cannot reach the threshold by inventing device ids. Trade-off:
    # two genuine reporters behind the same NAT count once.
    crowd_require_distinct_ips: bool = True
    # Reverse proxies in front of the API that append to X-Forwarded-For. 0 means
    # the header is ignored and the socket peer is used (it is client-controlled
    # otherwise). Fly.io / Caddy: 1. Cloudflare in front of Caddy: 2.
    trusted_proxy_hops: int = 0

    # Sensor
    sensor_stale_s: int = 900
    sensor_event_fresh_s: int = 1800  # sensor DOWN/UP older than this no longer authoritative

    # Jobs
    pattern_mining_hour: int = 2
    pattern_mining_minute: int = 30
    scheduler_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()
