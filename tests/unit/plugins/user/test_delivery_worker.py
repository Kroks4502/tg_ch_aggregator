from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telethon import TelegramClient
from telethon.errors import FloodWaitError, MultiError
from telethon.tl.functions import channels, messages
from telethon.types import InputPeerChannel

from clients import UserTelegramClient
from plugins.user.delivery import worker

PEER = InputPeerChannel(123, 1)


@pytest.mark.parametrize(
    "request_factory",
    [
        lambda: messages.SendMessageRequest(peer=PEER, message="Text"),
        lambda: messages.ForwardMessagesRequest(from_peer=PEER, to_peer=PEER, id=[42]),
        lambda: messages.EditMessageRequest(peer=PEER, id=42, message="Edited"),
    ],
)
async def test_ambiguous_mutation_is_not_retried(mocker, request_factory):
    client = UserTelegramClient(None, 123, "test")
    request = request_factory()
    rpc = mocker.patch.object(TelegramClient, "__call__", side_effect=ConnectionError("connection lost"))
    command = SimpleNamespace(id=1, attempts=1)
    mocker.patch.object(worker, "_claim_command", return_value=(command, []))
    status = mocker.patch.object(worker, "_set_command")

    async def dispatch(client, _command, _events):
        await client(request)

    mocker.patch.object(worker, "_dispatch", side_effect=dispatch)
    assert await worker.process_one(client)
    assert [call.args[1] for call in status.await_args_list] == ["sending", "reconcile"]
    rpc.assert_awaited_once()


@pytest.mark.parametrize(
    ("batch_outcome", "expected"), [("success", "done"), ("flood", "pending"), ("partial", "reconcile")]
)
async def test_batched_delete_tracks_success_total_rejection_and_partial_failure(mocker, batch_outcome, expected):
    client = UserTelegramClient(None, 123, "test")
    mocker.patch.object(client, "get_input_entity", return_value=PEER)
    command = SimpleNamespace(id=1, attempts=1)
    mocker.patch.object(worker, "_claim_command", return_value=(command, []))
    status = mocker.patch.object(worker, "_set_command")

    async def call(requests, **_kwargs):
        assert status.await_args.args[1] == "sending"
        assert len(requests) == 2
        assert all(isinstance(request, channels.DeleteMessagesRequest) for request in requests)
        if batch_outcome == "success":
            return [object(), object()]
        first_error = FloodWaitError(request=requests[0], capture=3) if batch_outcome == "flood" else None
        raise MultiError(
            [first_error, FloodWaitError(request=requests[1], capture=7)],
            [None if first_error else object(), None],
            requests,
        )

    rpc = mocker.patch.object(TelegramClient, "__call__", side_effect=call)

    async def dispatch(client, _command, _events):
        await client.delete_messages(PEER, range(1, 102))
        return True

    mocker.patch.object(worker, "_dispatch", side_effect=dispatch)
    assert await worker.process_one(client)
    assert [call.args[1] for call in status.await_args_list] == ["sending", expected]
    if expected == "pending":
        assert status.await_args.kwargs["delay"].total_seconds() == 7
    rpc.assert_awaited_once()


async def test_short_flood_wait_escapes_telethon_without_sleeping_in_sender(mocker):
    client = UserTelegramClient(None, 123, "test")
    request = messages.EditMessageRequest(peer=PEER, id=42, message="Updated")
    send = mocker.patch.object(client._sender, "send")
    send.side_effect = AsyncMock(side_effect=FloodWaitError(request=request, capture=5))
    sleep = mocker.patch("telethon.client.users.asyncio.sleep")
    command = SimpleNamespace(id=1, attempts=1)
    mocker.patch.object(worker, "_claim_command", return_value=(command, []))
    status = mocker.patch.object(worker, "_set_command")

    async def dispatch(client, _command, _events):
        await client(request)

    mocker.patch.object(worker, "_dispatch", side_effect=dispatch)
    assert client.flood_sleep_threshold == 60
    assert await worker.process_one(client)
    assert client.flood_sleep_threshold == 60
    sleep.assert_not_awaited()
    send.assert_called_once()
    assert [call.args[1] for call in status.await_args_list] == ["sending", "pending"]
    assert status.await_args.kwargs["delay"].total_seconds() == 5


async def test_flood_wait_after_a_successful_mutation_does_not_repeat_the_mutation(mocker):
    client = UserTelegramClient(None, 123, "test")
    mocker.patch.object(TelegramClient, "__call__", return_value=object())
    command = SimpleNamespace(id=1, attempts=1)
    mocker.patch.object(worker, "_claim_command", return_value=(command, []))
    status = mocker.patch.object(worker, "_set_command")

    async def dispatch(client, _command, _events):
        await client(messages.SendMessageRequest(peer=PEER, message="Text"))
        raise FloodWaitError(request=None, capture=5)

    mocker.patch.object(worker, "_dispatch", side_effect=dispatch)
    assert await worker.process_one(client)
    assert [call.args[1] for call in status.await_args_list] == ["sending", "reconcile"]
