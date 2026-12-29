from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from telethon.errors import RpcCallFailError
from telethon.tl.functions.messages import GetDialogsRequest
from telethon.tl.functions.updates import GetStateRequest
from telethon.types import InputPeerEmpty, MessageActionPinMessage, MessageService, PeerChannel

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


@pytest.mark.parametrize("outcome", ["recovered", "exhausted", "other_request"])
async def test_unread_scan_retries_only_temporary_dialog_failure(mocker, outcome):
    db = mocker.patch.object(unread, "AsyncSessionLocal").return_value.__aenter__.return_value
    db.scalars = AsyncMock(return_value=Mock(all=Mock(return_value=[1])))
    client = Mock()
    dialog = SimpleNamespace(id=1, unread_count=1)
    message = SimpleNamespace(id=10, chat_id=dialog.id, date=datetime.now(UTC), grouped_id=None)
    sleep = mocker.patch.object(unread.asyncio, "sleep")
    publish = mocker.patch.object(unread, "handle_new_messages")

    async def failed_page(request):
        yield dialog
        raise RpcCallFailError(request)

    request = (
        GetStateRequest()
        if outcome == "other_request"
        else GetDialogsRequest(offset_date=None, offset_id=0, offset_peer=InputPeerEmpty(), limit=100, hash=0)
    )
    client.iter_dialogs.side_effect = [
        failed_page(request),
        stream(dialog) if outcome == "recovered" else failed_page(request),
    ]
    client.iter_messages.side_effect = [stream(message), stream(message)]

    if outcome == "recovered":
        await unread.processing_unread_messages_job(client)
        publish.assert_awaited_once_with(client, [message])
    else:
        with pytest.raises(RpcCallFailError):
            await unread.processing_unread_messages_job(client)
        publish.assert_not_awaited()

    if outcome == "other_request":
        client.iter_dialogs.assert_called_once()
        sleep.assert_not_awaited()
    else:
        assert client.iter_dialogs.call_count == 2
        sleep.assert_awaited_once()
        assert 30 <= sleep.await_args.args[0] <= 60
