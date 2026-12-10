import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from plugins.user.utils.album_collector import AlbumCollector


async def test_album_collector_orders_items_and_separates_chats():
    collector = AlbumCollector()
    collector.TIMEOUT = 0
    received = asyncio.Queue()

    async def save(messages):
        await received.put([message.id for message in messages])

    try:
        for chat_id, message_id in [(1, 3), (2, 2), (1, 1)]:
            await collector.add(chat_id, 42, SimpleNamespace(id=message_id), save)

        groups = [await asyncio.wait_for(received.get(), timeout=1) for _ in range(2)]
        assert sorted(groups) == [[1, 3], [2]]
        assert received.empty()
    finally:
        await collector.close()


async def test_album_collector_close_waits_for_running_callback_and_rejects_new_items():
    collector = AlbumCollector()
    collector.TIMEOUT = 0
    started = asyncio.Event()
    finished = asyncio.Event()

    async def save(_messages):
        started.set()
        try:
            await asyncio.Future()
        finally:
            await asyncio.sleep(0)
            finished.set()

    await collector.add(1, 42, SimpleNamespace(id=1), save)
    await asyncio.wait_for(started.wait(), timeout=1)
    await asyncio.wait_for(collector.close(), timeout=1)

    ignored = AsyncMock()
    await collector.add(1, 43, SimpleNamespace(id=2), ignored)
    await collector.close()

    assert finished.is_set()
    ignored.assert_not_awaited()
