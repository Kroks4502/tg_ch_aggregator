from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import DeleteMessage
from aiogram.types import Chat, Message, Update, User


async def test_pending_input_reports_duplicate_even_when_previous_menu_cannot_be_deleted(mocker):
    from plugins.bot.handlers.source import add
    from plugins.bot.router import CallbackQueryRouter, _arm_wait_input

    router = CallbackQueryRouter()
    state = AsyncMock()
    await _arm_wait_input(state, add.add_source_waiting_input, "/c/-10001/s/:add/", 42, 1)
    state.get_data.return_value = state.update_data.await_args.kwargs
    mocker.patch.object(add, "_get_channel_entity", side_effect=ValueError(add.ERROR_EXISTED_SOURCE))
    render = mocker.patch("plugins.bot.router._send_final_text")
    notify = mocker.patch("plugins.bot.router._send_to_admins")
    message = mocker.Mock(from_user=User(id=42, is_bot=False, first_name="User"), reply=AsyncMock())
    message.bot.delete_message = AsyncMock(
        side_effect=TelegramForbiddenError(DeleteMessage(chat_id=42, message_id=1), "MESSAGE_DELETE_FORBIDDEN")
    )

    await router._handle_wait_input(message, state)

    assert render.await_count == 1
    assert render.await_args.kwargs["text"] == add.ERROR_EXISTED_SOURCE
    state.clear.assert_awaited_once()
    notify.assert_not_awaited()
    message.bot.delete_message.assert_awaited_once_with(chat_id=42, message_id=1)


@pytest.mark.asyncio
@pytest.mark.parametrize("is_admin", [True, False])
@pytest.mark.parametrize("text", ["/f_42@example_bot", "pending input"])
async def test_admin_command_and_pending_input_check_access(mocker, is_admin, text):
    from plugins.bot.router import CallbackQueryRouter, _arm_wait_input

    dispatcher = Dispatcher()
    router = CallbackQueryRouter()
    dispatcher.include_router(router.root_router)
    mocker.patch("plugins.bot.middlewares.admin.is_admin", return_value=is_admin)
    mocker.patch.object(Bot, "usernames", return_value=("example_bot",))
    denied = mocker.patch.object(Message, "answer", new_callable=AsyncMock)
    mocker.patch("plugins.bot.router._send_final_text")
    handler = AsyncMock()

    @router.page(path=r"/f/\d+/", command=True)
    async def detail(menu):
        await handler(menu.path.get_value("f"))

    @router.wait_input()
    async def pending_input(menu):
        await handler(menu.path.get_value("f"))

    async with Bot("123:test") as bot:
        if text == "pending input":
            state = dispatcher.fsm.get_context(bot=bot, chat_id=42, user_id=42)
            await _arm_wait_input(state, pending_input, "/f/42/")

        await dispatcher.feed_update(
            bot,
            Update(
                update_id=1,
                message=Message(
                    message_id=1,
                    from_user=User(id=42, is_bot=False, first_name="User"),
                    date=datetime.now(UTC),
                    chat=Chat(id=42, type="private"),
                    text=text,
                ),
            ),
        )

    if is_admin:
        handler.assert_awaited_once_with(42)
    else:
        handler.assert_not_awaited()
        denied.assert_awaited_once()


@pytest.mark.parametrize("is_admin", [True, False])
async def test_nested_admin_callback_acknowledges_and_checks_access(mocker, is_admin):
    from aiogram.types import CallbackQuery

    from plugins.bot.router import CallbackQueryRouter

    dispatcher = Dispatcher()
    router = CallbackQueryRouter()
    dispatcher.include_router(router.root_router)
    mocker.patch("plugins.bot.middlewares.admin.is_admin", return_value=is_admin)
    answer = mocker.patch.object(CallbackQuery, "answer", new_callable=AsyncMock)
    render = mocker.patch("plugins.bot.router._send_final_text")
    handler = AsyncMock(return_value="Sources")

    @router.page(path=r"/s/", pagination=True)
    async def sources(menu):
        return await handler(menu.path.get_value("c"))

    async with Bot("123:test") as bot:
        await dispatcher.feed_update(
            bot,
            Update(
                update_id=1,
                callback_query=CallbackQuery(
                    id="callback",
                    from_user=User(id=42, is_bot=False, first_name="User"),
                    chat_instance="private",
                    data="/c/-10001/s/p/2/",
                ),
            ),
        )

    answer.assert_awaited_once()
    if is_admin:
        handler.assert_awaited_once_with(-10001)
        assert render.await_args.kwargs["text"] == "Sources"
    else:
        handler.assert_not_awaited()
        render.assert_not_awaited()
