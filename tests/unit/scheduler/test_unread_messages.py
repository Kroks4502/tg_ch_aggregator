from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from telethon.types import MessageActionPinMessage, MessageService, PeerChannel

from scheduler.jobs import processing_unread_messages as unread


async def stream(*items):
    for item in items:
        yield item


@pytest.mark.asyncio
async def test_unread_scan_completes_albums_and_processes_chats_in_order(mocker):
    start = datetime(2026, 1, 1, tzinfo=UTC)

    def message(chat_id, message_id, grouped_id=None):
        return SimpleNamespace(
            id=message_id, chat_id=chat_id, grouped_id=grouped_id, date=start + timedelta(seconds=message_id)
        )

    oldest_album_item = message(1, 1, 10)
    newer_album_item = message(1, 2, 10)
    second_album = [message(2, 4, 10), message(2, 5, 10)]
    single = message(1, 6)
    service = MessageService(
        id=3, peer_id=PeerChannel(1), date=start + timedelta(seconds=3), action=MessageActionPinMessage()
    )

    db = mocker.patch.object(unread, "AsyncSessionLocal").return_value.__aenter__.return_value
    db.scalars = AsyncMock(return_value=Mock(all=Mock(return_value=[1, 2, 3])))
    client = Mock()
    client.iter_dialogs.return_value = stream(
        SimpleNamespace(id=1, unread_count=3),
        SimpleNamespace(id=2, unread_count=2),
        SimpleNamespace(id=3, unread_count=0),
        SimpleNamespace(id=4, unread_count=2),
    )
    client.iter_messages.side_effect = [
        stream(single, service, newer_album_item),
        stream(oldest_album_item, message(1, 0), message(1, -1, 10)),
        stream(*reversed(second_album)),
        stream(),
    ]
    processed = Mock()
    mocker.patch.object(unread, "handle_new_messages", side_effect=lambda *args: processed.published(*args))
    mocker.patch.object(unread, "on_service_message", side_effect=lambda *args: processed.service(*args))

    await unread.processing_unread_messages_job(client)

    assert client.iter_messages.call_args_list == [
        call(1, limit=3),
        call(1, max_id=2, limit=9),
        call(2, limit=2),
        call(2, max_id=4, limit=9),
    ]
    assert processed.mock_calls == [
        call.published(client, [oldest_album_item, newer_album_item]),
        call.service(client, service),
        call.published(client, second_album),
        call.published(client, [single]),
    ]
