"""Small cache abstraction: in-memory now, Redis later behind the same interface.

Redis becomes necessary only when the poller/web/MQTT run as separate
processes; until then a process-local dict is sufficient and dependency-free.
"""

import time
from abc import ABC, abstractmethod
from typing import Any


class Cache(ABC):
    @abstractmethod
    async def get(self, key: str) -> Any | None: ...

    @abstractmethod
    async def set(self, key: str, value: Any, ttl_s: int | None = None) -> None: ...

    @abstractmethod
    async def delete(self, key: str) -> None: ...


class InMemoryCache(Cache):
    def __init__(self) -> None:
        self._store: dict[str, tuple[Any, float | None]] = {}

    async def get(self, key: str) -> Any | None:
        item = self._store.get(key)
        if item is None:
            return None
        value, expires = item
        if expires is not None and time.monotonic() > expires:
            del self._store[key]
            return None
        return value

    async def set(self, key: str, value: Any, ttl_s: int | None = None) -> None:
        expires = time.monotonic() + ttl_s if ttl_s else None
        self._store[key] = (value, expires)

    async def delete(self, key: str) -> None:
        self._store.pop(key, None)


_cache: Cache | None = None


def get_cache() -> Cache:
    global _cache
    if _cache is None:
        from gatesense.config import get_settings

        settings = get_settings()
        if settings.redis_url:
            _cache = RedisCache(settings.redis_url)
        else:
            _cache = InMemoryCache()
    return _cache


class RedisCache(Cache):
    """Redis-backed cache, activated when REDIS_URL is set."""

    def __init__(self, url: str) -> None:
        try:
            import redis.asyncio as aioredis
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("REDIS_URL set but the 'redis' package is not installed") from exc
        self._redis = aioredis.from_url(url)

    async def get(self, key: str) -> Any | None:
        import json

        raw = await self._redis.get(key)
        return json.loads(raw) if raw is not None else None

    async def set(self, key: str, value: Any, ttl_s: int | None = None) -> None:
        import json

        await self._redis.set(key, json.dumps(value, default=str), ex=ttl_s)

    async def delete(self, key: str) -> None:
        await self._redis.delete(key)
