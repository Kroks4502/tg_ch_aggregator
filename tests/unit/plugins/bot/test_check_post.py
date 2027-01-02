from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.types import CallbackQuery, Chat, Message, MessageOriginChannel, Update, User

from main import _load_bot_handlers
from models import MessageHistory
from plugins.bot.fsm_storage import ExpiringMemoryStorage
from plugins.bot.handlers.option import check_post
from plugins.bot.menu import Menu

ORIGIN_ID = -1000000000123


def make_forwarded_post(**kwargs):
    date = datetime.now(UTC)
    return Message(
        message_id=2,
        date=date,
        chat=Chat(id=42, type="private"),
        from_user=User(id=42, is_bot=False, first_name="Admin"),
        forward_origin=MessageOriginChannel(
            date=date,
            chat=Chat(id=ORIGIN_ID, type="channel"),
            message_id=17,
        ),
        **kwargs,
    )


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (None, "отсутствует в истории"),
        ({"category_id": -1000000000321, "category_message_id": 9}, "публикацию](https://t.me/c/321/9)"),
        ({"deleted_at": datetime.now(UTC)}, "удалён в источнике"),
        ({"repeat_history_id": 55}, "отмечен как повтор"),
        ({}, "публикация не сохранена"),
    ],
)
async def test_forwarded_post_returns_history_status(mocker, fields, expected):
    db = mocker.patch.object(check_post, "AsyncSessionLocal").return_value.__aenter__.return_value
    db.scalar.return_value = MessageHistory(data={}, **fields) if fields is not None else None

    result = await check_post.check_post_waiting_input(make_forwarded_post(), Menu("/o/:check_post/", user_id=42))

    assert expected in result
    query = db.scalar.await_args_list[0].args[0]
    where = str(query.whereclause)
    assert "source_message_id" in where and "source_forward_from_message_id" in where
    assert set(query.whereclause.compile().params.values()) == {ORIGIN_ID, 17}


async def test_check_post_menu_accepts_forwarded_text_starting_with_a_slash(mocker):
    dispatcher = Dispatcher(storage=ExpiringMemoryStorage(ttl=3600))
    _load_bot_handlers(dispatcher)
    mocker.patch("plugins.bot.middlewares.admin.is_admin", return_value=True)
    mocker.patch.object(CallbackQuery, "answer", new_callable=AsyncMock)
    render = mocker.patch("plugins.bot.router._send_final_text")
    db = mocker.patch.object(check_post, "AsyncSessionLocal").return_value.__aenter__.return_value
    db.scalar.return_value = MessageHistory(filter_id=8, data={})
    post = make_forwarded_post(text="/cancel copied from a channel")

    async with Bot("123:test") as bot:
        await dispatcher.feed_update(
            bot,
            Update(
                update_id=1,
                callback_query=CallbackQuery(
                    id="options",
                    from_user=post.from_user,
                    chat_instance="private",
                    data="/o/",
                ),
            ),
        )
        options = render.await_args.kwargs["markup"]
        assert any(button.callback_data == "/o/:check_post/" for row in options.inline_keyboard for button in row)

        await dispatcher.feed_update(
            bot,
            Update(
                update_id=2,
                callback_query=CallbackQuery(
                    id="check_post",
                    from_user=post.from_user,
                    chat_instance="private",
                    message=post,
                    data="/o/:check_post/",
                ),
            ),
        )
        assert "Перешли пост" in render.await_args.kwargs["text"]

        await dispatcher.feed_update(bot, Update(update_id=3, message=post))

    assert "был отфильтрован" in render.await_args.kwargs["text"]
    assert render.await_args.kwargs["markup"].inline_keyboard[0][0].callback_data == "/f/8/"
    db.scalar.assert_awaited_once()
