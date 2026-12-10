import asyncio
from types import SimpleNamespace

import pytest

import main


@pytest.mark.asyncio
async def test_userbot_failure_stops_and_awaits_polling(mocker):
    polling = asyncio.Event()
    stop_polling = asyncio.Event()
    polling_has_exited = asyncio.Event()

    async def run_polling(*args, **kwargs):
        polling.set()
        try:
            await stop_polling.wait()
        finally:
            polling_has_exited.set()

    async def request_stop():
        stop_polling.set()
        await polling_has_exited.wait()

    async def fail_userbot(*args):
        await polling.wait()
        raise RuntimeError("userbot disconnected")

    mocker.patch.object(main, "IS_ONLY_BOT", False)
    mocker.patch.object(main, "_run_userbot", side_effect=fail_userbot)
    dispatcher = SimpleNamespace(start_polling=run_polling, stop_polling=request_stop)

    with pytest.raises(RuntimeError, match="userbot disconnected"):
        await main._run_workers(dispatcher, None, None, None, asyncio.Event())

    assert polling_has_exited.is_set()
