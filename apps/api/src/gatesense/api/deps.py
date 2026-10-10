"""Shared FastAPI dependencies: DB session, device auth, crowd rate limiting."""

import hashlib
import hmac
from collections.abc import AsyncIterator

from fastapi import HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from gatesense.cache import get_cache
from gatesense.config import get_settings
from gatesense.db import get_session
from gatesense.models import SensorDevice


async def get_db_session() -> AsyncIterator[AsyncSession]:
    async for session in get_session():
        yield session


def hash_device(device_id: str) -> str:
    return hashlib.sha256(device_id.encode()).hexdigest()[:32]


def hash_ip(ip: str | None) -> str | None:
    if not ip:
        return None
    return hashlib.sha256(ip.encode()).hexdigest()[:32]


def client_ip(request: Request) -> str | None:
    """Client address used for rate limiting and crowd-confirm counting.

    X-Forwarded-For is client-controlled unless a proxy we run appended to it, so
    it is only read when ``trusted_proxy_hops`` says how many such proxies there
    are — and then the entry that the outermost trusted proxy added, counted from
    the right, never the left-most value the client can forge.
    """
    hops = get_settings().trusted_proxy_hops
    if hops > 0:
        fwd = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
        if len(fwd) >= hops:
            return fwd[-hops]
    return request.client.host if request.client else None


async def verify_device_token(
    session: AsyncSession, device_id: str, raw_token: str | None
) -> SensorDevice:
    """Return the SensorDevice iff sha256(raw_token) matches its token_hash.

    device_id lives in the request body (GateEventIn), so this is called from
    the webhook handler rather than wired as a pure dependency.
    """
    if not raw_token:
        raise HTTPException(status_code=401, detail="missing device token")
    device = await session.get(SensorDevice, device_id)
    if device is None or not device.token_hash:
        raise HTTPException(status_code=401, detail="unknown device")
    computed = hashlib.sha256(raw_token.encode()).hexdigest()
    if not hmac.compare_digest(computed, device.token_hash):
        raise HTTPException(status_code=401, detail="invalid device token")
    return device


async def check_rate_limit(device_hash: str, ip_hash: str | None) -> None:
    """Sliding one-shot limiter: reject if a key is present, else arm both keys."""
    settings = get_settings()
    cache = get_cache()
    ttl = settings.rate_limit_per_device_s
    keys = [f"rl:report:{device_hash}"]
    if ip_hash:
        keys.append(f"rl:report:{ip_hash}")
    for key in keys:
        if await cache.get(key) is not None:
            raise HTTPException(
                status_code=429,
                detail="too many reports; slow down",
                headers={"Retry-After": str(ttl)},
            )
    for key in keys:
        await cache.set(key, 1, ttl_s=ttl)
