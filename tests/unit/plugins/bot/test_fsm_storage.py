import asyncio

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.redis import RedisStorage
from redis.exceptions import ConnectionError

from plugins.bot.fsm_storage import ExpiringMemoryStorage, create_fsm_storage


@pytest.mark.asyncio
async def test_memory_reads_and_clear_do_not_retain_records(monkeypatch):
    monkeypatch.delenv("FSM_STORAGE", raising=False)
    monkeypatch.delenv("FSM_TTL_SECONDS", raising=False)
    storage = await create_fsm_storage()
    assert isinstance(storage, ExpiringMemoryStorage)
    assert storage._ttl == 3600

    for user_id in range(10_000):
        context = FSMContext(storage, StorageKey(bot_id=1, chat_id=user_id, user_id=user_id))
        assert await context.get_state() is None
        assert await context.get_data() == {}
        await context.set_state("waiting")
        await context.update_data(handler="add_source")
        assert await context.get_state() == "waiting"
        assert await context.get_data() == {"handler": "add_source"}
        await context.clear()

    assert not storage._states
    assert not storage._data
    await storage.close()


@pytest.mark.asyncio
async def test_memory_expires_abandoned_state_and_data(monkeypatch):
    monkeypatch.setenv("FSM_STORAGE", "memory")
    monkeypatch.setenv("FSM_TTL_SECONDS", "1")
    storage = await create_fsm_storage()
    context = FSMContext(storage, StorageKey(bot_id=1, chat_id=2, user_id=3))
    try:
        await context.set_state("waiting")
        await context.set_data({"handler": "add_source"})
        assert await context.get_state() == "waiting"
        assert await context.get_data() == {"handler": "add_source"}
        await asyncio.sleep(1.05)
        assert not storage._states
        assert not storage._data
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_redis_uses_configured_ttl_and_checks_connection(monkeypatch, mocker):
    monkeypatch.setenv("FSM_STORAGE", "redis")
    monkeypatch.setenv("FSM_TTL_SECONDS", "120")
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/4")
    redis = mocker.patch("redis.asyncio.client.Redis.ping", new_callable=mocker.AsyncMock)
    storage = await create_fsm_storage()
    try:
        assert isinstance(storage, RedisStorage)
        assert storage.state_ttl == storage.data_ttl == 120
        assert storage.key_builder.build(StorageKey(1, 2, 3), "state") == "tg_ch_aggregator:fsm:1:2:3:state"
        redis.assert_awaited_once()
    finally:
        await storage.close()


@pytest.mark.asyncio
async def test_redis_connection_failure_does_not_fall_back(monkeypatch, mocker):
    monkeypatch.setenv("FSM_STORAGE", "redis")
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379")
    storage = mocker.patch.object(RedisStorage, "from_url").return_value
    storage.redis.ping = mocker.AsyncMock(side_effect=ConnectionError("connection failed"))
    storage.close = mocker.AsyncMock()

    with pytest.raises(RuntimeError, match="Could not connect to Redis"):
        await create_fsm_storage()

    storage.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variable", "value"),
    [("FSM_STORAGE", "unknown"), ("FSM_TTL_SECONDS", "0"), ("FSM_TTL_SECONDS", "text")],
)
async def test_rejects_invalid_fsm_settings(monkeypatch, variable, value):
    monkeypatch.setenv(variable, value)
    with pytest.raises(ValueError, match=variable):
        await create_fsm_storage()
