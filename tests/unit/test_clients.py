from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramNetworkError, TelegramServerError
from aiogram.methods import GetChat, GetUpdates

from clients import _log_polling_outages


@pytest.mark.parametrize("errors", [(TelegramServerError, TelegramNetworkError), (TelegramNetworkError,)])
async def test_polling_logs_one_outage_until_first_success(caplog, errors):
    caplog.set_level("INFO", logger="clients")
    middleware = _log_polling_outages()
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
