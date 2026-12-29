from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telethon.errors import FloodWaitError

from plugins.user.delivery import worker


async def test_flood_wait_reschedules_the_durable_command(mocker):
    command = SimpleNamespace(id=1, attempts=1)
    client = SimpleNamespace(send_message=AsyncMock(side_effect=FloodWaitError(request=None, capture=90)))
    mocker.patch.object(worker, "_claim_command", return_value=(command, []))
    status = mocker.patch.object(worker, "_set_command")

    async def dispatch(sender, _command, _events):
        await sender.send_message(20, "text")

    mocker.patch.object(worker, "_dispatch", side_effect=dispatch)
    assert await worker.process_one(client)
    assert [call.args[1] for call in status.await_args_list] == ["sending", "pending"]
    assert status.await_args.kwargs["delay"].total_seconds() == 90


@pytest.mark.parametrize("operation", ["send_message", "forward_messages", "delete_messages"])
async def test_ambiguous_mutation_is_not_retried(mocker, operation):
    command = SimpleNamespace(id=1, attempts=1)
    request = AsyncMock(side_effect=ConnectionError("connection lost"))
    client = SimpleNamespace(**{operation: request})
    mocker.patch.object(worker, "_claim_command", return_value=(command, []))
    status = mocker.patch.object(worker, "_set_command")

    async def dispatch(sender, _command, _events):
        try:
            await getattr(sender, operation)(20, 42)
        except ConnectionError:
            return True

    mocker.patch.object(worker, "_dispatch", side_effect=dispatch)
    assert await worker.process_one(client)
    assert [call.args[1] for call in status.await_args_list] == ["sending", "reconcile"]
    request.assert_awaited_once()


async def test_short_flood_wait_escapes_telethon_without_sleeping_in_sender(mocker):
    from clients import UserTelegramClient
    from telethon.tl.functions.messages import EditMessageRequest
    from telethon.types import InputPeerChannel

    client = UserTelegramClient(None, 123, "test")
    request = EditMessageRequest(peer=InputPeerChannel(123, 1), id=42, message="Updated")
    send = mocker.patch.object(client._sender, "send")
    send.side_effect = AsyncMock(side_effect=FloodWaitError(request=request, capture=5))
    sleep = mocker.patch("telethon.client.users.asyncio.sleep")
    command = SimpleNamespace(id=1, attempts=1)
    mocker.patch.object(worker, "_claim_command", return_value=(command, []))
    status = mocker.patch.object(worker, "_set_command")

    async def dispatch(sender, _command, _events):
        await sender(request)

    mocker.patch.object(worker, "_dispatch", side_effect=dispatch)
    assert client.flood_sleep_threshold == 60
    assert await worker.process_one(client)
    assert client.flood_sleep_threshold == 60
    sleep.assert_not_awaited()
    send.assert_called_once()
    assert [call.args[1] for call in status.await_args_list] == ["sending", "pending"]
    assert status.await_args.kwargs["delay"].total_seconds() == 5
