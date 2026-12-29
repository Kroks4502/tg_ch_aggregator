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


@pytest.mark.parametrize(("backoff", "remaining"), [(1, 4), (5, 0), (6, 0)])
async def test_polling_honors_retry_after_and_logs_recovery_in_production(mocker, caplog, tmp_path, backoff, remaining):
    import logging

    from aiogram.exceptions import TelegramRetryAfter

    import settings

    logger = logging.getLogger("clients")
    caplog.set_level(logging.INFO)
    mocker.patch.object(settings, "DEVELOP_MODE", False)
    mocker.patch.object(settings, "LOGS_DIR", tmp_path)
    mocker.patch.object(logger, "level", logger.level)
    settings.configure_logging()
    assert logger.level == logging.INFO

    clock = mocker.patch("clients.monotonic", return_value=100.0)
    wait = mocker.patch("clients.sleep", new_callable=AsyncMock)
    wait.side_effect = lambda delay: setattr(clock, "return_value", clock.return_value + delay)
    middleware = _log_polling_outages()
    bot = SimpleNamespace(id=123)
    updates = GetUpdates()
    request = AsyncMock(side_effect=TelegramRetryAfter(updates, "rate limit", retry_after=5))

    with pytest.raises(TelegramRetryAfter):
        await middleware(request, bot, updates)
    wait.assert_not_awaited()

    clock.return_value = 100.0 + backoff
    chat = GetChat(chat_id=42)
    request.side_effect = None
    request.return_value = []
    await middleware(request, bot, chat)
    wait.assert_not_awaited()

    await middleware(request, bot, updates)
    await middleware(request, bot, updates)
    if remaining:
        wait.assert_awaited_once_with(remaining)
    else:
        wait.assert_not_awaited()
    assert sum("Telegram polling recovered" in record.message for record in caplog.records) == 1
