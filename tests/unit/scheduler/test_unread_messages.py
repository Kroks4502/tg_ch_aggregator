from contextlib import nullcontext
from datetime import UTC, datetime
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


def dialog(chat_id, read_through, top_message, unread_count):
    return SimpleNamespace(
        id=chat_id,
        unread_count=unread_count,
        dialog=SimpleNamespace(read_inbox_max_id=read_through, top_message=top_message),
    )


def message(message_id, grouped_id=None):
    return SimpleNamespace(id=message_id, grouped_id=grouped_id)


def setup_scan(mocker, *dialogs):
    db = mocker.patch.object(unread, "AsyncSessionLocal").return_value.__aenter__.return_value
    db.scalars = AsyncMock(return_value=Mock(all=Mock(return_value=[1, 2, 3])))
    client = Mock()
    client.iter_dialogs.return_value = stream(*dialogs)
    mocker.patch.object(unread, "unread_scan_lock", return_value=nullcontext(True))
    release = mocker.patch.object(unread, "release_unread_scan")
    return (
        client,
        mocker.patch.object(unread, "enqueue_unread_batch"),
        mocker.patch.object(unread, "enqueue_unread_ack"),
        release,
    )


async def test_unread_scan_keeps_albums_in_one_batch_and_restores_first_album(mocker):
    mocker.patch.object(unread, "UNREAD_BATCH_SIZE", 3)
    client, enqueue_batch, enqueue, release = setup_scan(
        mocker, dialog(1, 2, 10, 8), dialog(2, 10, 11, 1), dialog(3, 1, 1, 0), dialog(4, 1, 2, 1)
    )
    first_album = [message(i, 100) for i in range(1, 5)]
    second_album = [message(i, 200) for i in (7, 8)]
    service = MessageService(
        id=6, peer_id=PeerChannel(1), date=datetime(2026, 1, 1, tzinfo=UTC), action=MessageActionPinMessage()
    )
    fifth, ninth, tenth, other = map(message, (5, 9, 10, 11))
    client.iter_messages.side_effect = [
        stream(*first_album[2:], fifth, service, *second_album, ninth, tenth),
        stream(first_album[1], first_album[0]),
        stream(other),
    ]

    await unread.processing_unread_messages_job(client)

    assert client.iter_messages.call_args_list == [
        call(1, min_id=2, max_id=11, reverse=True),
        call(1, max_id=3, limit=9),
        call(2, min_id=10, max_id=12, reverse=True),
    ]
    assert enqueue_batch.await_args_list == [
        call(1, first_album),
        call(1, [fifth, *second_album]),
        call(1, [ninth, tenth]),
        call(2, [other]),
    ]
    assert enqueue.await_args_list == [call(1, 10), call(2, 11)]
    release.assert_awaited_once()


async def test_unread_scan_commits_partial_batches_without_ack_if_read_fails(mocker):
    mocker.patch.object(unread, "UNREAD_BATCH_SIZE", 2)
    client, enqueue_batch, enqueue, release = setup_scan(mocker, dialog(1, 0, 20, 20))

    async def interrupted():
        for i in range(1, 5):
            yield message(i)
        enqueue_batch.assert_awaited_once()
        raise ConnectionError("dialog interrupted")

    client.iter_messages.return_value = interrupted()
    with pytest.raises(ConnectionError, match="dialog interrupted"):
        await unread.processing_unread_messages_job(client)

    assert [item.id for item in enqueue_batch.await_args.args[1]] == [1, 2]
    enqueue.assert_not_awaited()
    release.assert_not_awaited()


@pytest.mark.parametrize("outcome", ["recovered", "exhausted", "other_request"])
async def test_unread_scan_retries_only_temporary_dialog_failure(mocker, outcome):
    client, enqueue_batch, enqueue, release = setup_scan(mocker)
    unread_dialog = dialog(1, 0, 1, 1)
    request = (
        GetStateRequest()
        if outcome == "other_request"
        else GetDialogsRequest(offset_date=None, offset_id=0, offset_peer=InputPeerEmpty(), limit=100, hash=0)
    )

    async def failed_page():
        yield unread_dialog
        raise RpcCallFailError(request)

    client.iter_dialogs.side_effect = [
        failed_page(),
        stream(unread_dialog) if outcome == "recovered" else failed_page(),
    ]
    post = message(1)
    client.iter_messages.side_effect = [stream(post), stream(post)]
    sleep = mocker.patch.object(unread.asyncio, "sleep")

    if outcome == "recovered":
        await unread.processing_unread_messages_job(client)
    else:
        with pytest.raises(RpcCallFailError):
            await unread.processing_unread_messages_job(client)

    # A first dialog already committed before the listing failed. Re-enqueueing it
    # on the one allowed retry is safe because PostgreSQL deduplicates both rows.
    attempts = 1 if outcome == "other_request" else 2
    assert client.iter_dialogs.call_count == attempts
    assert enqueue_batch.await_args_list == [call(1, [post])] * attempts
    assert enqueue.await_args_list == [call(1, 1)] * attempts
    assert release.await_count == (1 if outcome == "recovered" else 0)
    if attempts == 1:
        sleep.assert_not_awaited()
    else:
        sleep.assert_awaited_once()
        assert 30 <= sleep.await_args.args[0] <= 60


async def test_unread_scan_acknowledges_service_only_dialog_without_enqueuing_delivery(mocker):
    client, enqueue_batch, enqueue, release = setup_scan(mocker, dialog(1, 0, 6, 1))
    service = MessageService(
        id=6, peer_id=PeerChannel(1), date=datetime(2026, 1, 1, tzinfo=UTC), action=MessageActionPinMessage()
    )
    client.iter_messages.return_value = stream(service)

    await unread.processing_unread_messages_job(client)

    enqueue_batch.assert_not_awaited()
    enqueue.assert_awaited_once_with(1, 6)
    release.assert_awaited_once()
