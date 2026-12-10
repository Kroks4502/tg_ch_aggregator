import asyncio
import os
from collections.abc import Mapping
from typing import Any

from aiogram.exceptions import DataNotDictLikeError
from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, DefaultKeyBuilder, StateType, StorageKey
from aiogram.fsm.storage.redis import RedisStorage
from redis.exceptions import RedisError


class ExpiringMemoryStorage(BaseStorage):
    """Keep state and data in memory with independent expiration on write."""

    def __init__(self, ttl: int) -> None:
        self._ttl = ttl
        self._states: dict[StorageKey, tuple[str, asyncio.TimerHandle]] = {}
        self._data: dict[StorageKey, tuple[dict[str, Any], asyncio.TimerHandle]] = {}

    def _set[T](self, entries: dict[StorageKey, tuple[T, asyncio.TimerHandle]], key: StorageKey, value: T | None):
        previous = entries.pop(key, None)
        if previous is not None:
            previous[1].cancel()
        if value is not None:
            expiry = asyncio.get_running_loop().call_later(self._ttl, entries.pop, key, None)
            entries[key] = (value, expiry)

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        self._set(self._states, key, state.state if isinstance(state, State) else state)

    async def get_state(self, key: StorageKey) -> str | None:
        entry = self._states.get(key)
        return entry[0] if entry is not None else None

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        if not isinstance(data, dict):
            raise DataNotDictLikeError(f"FSM data must be a dict, got {type(data).__name__}")
        self._set(self._data, key, data.copy() if data else None)

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        entry = self._data.get(key)
        return entry[0].copy() if entry is not None else {}

    async def close(self) -> None:
        for entries in (self._states, self._data):
            for _, expiry in entries.values():
                expiry.cancel()
            entries.clear()


async def create_fsm_storage() -> BaseStorage:
    backend = os.getenv("FSM_STORAGE", "").strip() or "memory"
    try:
        ttl = int(os.getenv("FSM_TTL_SECONDS", "").strip() or "3600")
    except ValueError:
        raise ValueError("FSM_TTL_SECONDS must be a positive integer") from None
    if ttl < 1:
        raise ValueError("FSM_TTL_SECONDS must be a positive integer")
    if backend == "memory":
        return ExpiringMemoryStorage(ttl)
    if backend != "redis":
        raise ValueError("FSM_STORAGE must be memory or redis")

    url = os.getenv("REDIS_URL", "").strip()
    if not url.startswith(("redis://", "rediss://")):
        raise ValueError("REDIS_URL must be a redis:// or rediss:// URL when FSM_STORAGE=redis")

    try:
        storage = RedisStorage.from_url(
            url,
            connection_kwargs={"socket_connect_timeout": 5, "socket_timeout": 5},
            key_builder=DefaultKeyBuilder(prefix="tg_ch_aggregator:fsm", with_bot_id=True),
            state_ttl=ttl,
            data_ttl=ttl,
        )
    except ValueError:
        raise ValueError("Invalid REDIS_URL") from None
    try:
        await asyncio.wait_for(storage.redis.ping(), timeout=5)
    except BaseException as exc:
        await storage.close()
        if isinstance(exc, (RedisError, TimeoutError, OSError)):
            raise RuntimeError("Could not connect to Redis for FSM storage") from None
        raise
    return storage


async def _check_storage() -> None:
    storage = await create_fsm_storage()
    await storage.close()


if __name__ == "__main__":
    asyncio.run(_check_storage())
