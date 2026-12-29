from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramNetworkError, TelegramRetryAfter, TelegramServerError
from aiogram.methods import GetChat, GetUpdates

import clients


@pytest.mark.parametrize("errors", [(TelegramServerError, TelegramNetworkError), (TelegramNetworkError,)])
async def test_polling_logs_one_outage_until_first_success(caplog, errors):
    caplog.set_level("INFO", logger="clients")
    middleware = clients._log_polling_outages()
    bot = SimpleNamespace(id=123)
    updates = GetUpdates()
    chat = GetChat(chat_id=42)
    request = AsyncMock(side_effect=TelegramNetworkError(chat, "connection reset"))

    with pytest.raises(TelegramNetworkError):
        await middleware(request, bot, chat)
    assert not caplog.records

    for error_type in errors:
        error = error_type(updates, "failed request")
        request.side_effect = error
        with pytest.raises(error_type) as failure:
            await middleware(request, bot, updates)
        assert failure.value is error

    request.side_effect = None
    request.return_value = []
    assert await middleware(request, bot, updates) == []
    await middleware(request, bot, updates)
    assert len(caplog.records) == 2
    assert "Telegram polling interrupted" in caplog.records[0].message
    assert f"failures={len(errors)}" in caplog.records[1].message


async def test_polling_waits_for_retry_after_before_returning_control(mocker, caplog):
    caplog.set_level("INFO", logger="clients")
    middleware = clients._log_polling_outages()
    bot = SimpleNamespace(id=123)
    updates = GetUpdates(offset=42)
    chat = GetChat(chat_id=42)
    request = AsyncMock(
        side_effect=[TelegramRetryAfter(chat, "rate limited", 8), TelegramRetryAfter(updates, "rate limited", 5), []]
    )
    sleep = mocker.patch.object(clients.asyncio, "sleep")

    with pytest.raises(TelegramRetryAfter):
        await middleware(request, bot, chat)
    sleep.assert_not_awaited()

    with pytest.raises(TelegramRetryAfter):
        await middleware(request, bot, updates)
    sleep.assert_awaited_once_with(5)
    assert request.await_count == 2

    assert await middleware(request, bot, updates) == []
    request.assert_awaited_with(bot, updates)
    assert updates.offset == 42
    assert "Telegram polling recovered" in caplog.text
