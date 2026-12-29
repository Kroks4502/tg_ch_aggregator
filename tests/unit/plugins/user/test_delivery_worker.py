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
