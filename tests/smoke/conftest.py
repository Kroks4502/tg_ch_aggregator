import os
import re
from pathlib import Path

import pytest
import pytest_asyncio
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.utils.token import TokenValidationError
from telethon import TelegramClient


def _env_or_skip(name: str) -> str:
    value = os.getenv(name)
    if not value:
        pytest.skip(f"environment variable {name} is not set")
    return value


def channel_id(name: str) -> int:
    value = os.getenv(name, "")
    if not re.fullmatch(r"-100[1-9][0-9]*", value):
        raise ValueError(f"{name} must be a Telegram channel ID in -100… format")
    return int(value)


def telegram_bot() -> Bot:
    token = os.getenv("TEST_TELEGRAM_BOT_TOKEN")
    if not token:
        raise ValueError("TEST_TELEGRAM_BOT_TOKEN is required")
    app_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if token.partition(":")[0] == app_token.partition(":")[0]:
        raise ValueError("Use a separate test bot so its polling does not compete with the application.")
    return Bot(token)


async def validate_bot_access(bot: Bot, source_id: int, category_id: int) -> None:
    if source_id == category_id:
        raise ValueError("The test source and destination must be different channels.")
    identity = await bot.get_me()
    for label, chat_id, permission in (
        ("source", source_id, "can_post_messages"),
        ("destination", category_id, "can_edit_messages"),
    ):
        try:
            member = await bot.get_chat_member(chat_id, identity.id)
        except TelegramAPIError:
            raise ValueError(f"@{identity.username} cannot access the {label} channel {chat_id}.") from None
        if member.status != "creator" and not getattr(member, permission, False):
            raise ValueError(f"@{identity.username} needs {permission} in the {label} channel {chat_id}.")


@pytest.fixture(scope="session")
def source_channel() -> int:
    _env_or_skip("TEST_TELEGRAM_SOURCE_CHANNEL_ID")
    try:
        return channel_id("TEST_TELEGRAM_SOURCE_CHANNEL_ID")
    except ValueError as error:
        pytest.fail(str(error), pytrace=False)


@pytest.fixture(scope="session")
def aggregator_channel() -> int:
    _env_or_skip("TEST_TELEGRAM_AGGREGATOR_CHANNEL_ID")
    try:
        return channel_id("TEST_TELEGRAM_AGGREGATOR_CHANNEL_ID")
    except ValueError as error:
        pytest.fail(str(error), pytrace=False)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def bot(source_channel, aggregator_channel):
    _env_or_skip("TEST_TELEGRAM_BOT_TOKEN")
    try:
        async with telegram_bot() as client:
            try:
                await validate_bot_access(client, source_channel, aggregator_channel)
                await client.get_updates(timeout=0)
                if os.getenv("TEST_TELEGRAM_CHECK_ROUTE") == "1":
                    from tests.smoke.telegram_route import check_route

                    await check_route(source_channel, aggregator_channel)
            except (TelegramAPIError, ValueError) as error:
                pytest.fail(str(error), pytrace=False)
            yield client
    except (TokenValidationError, ValueError) as error:
        pytest.fail(str(error), pytrace=False)


@pytest_asyncio.fixture(loop_scope="session")
async def telegram_user():
    session_file = os.getenv("TEST_TELEGRAM_USER_SESSION")
    if not session_file:
        yield None
        return
    session_path = Path(session_file).expanduser().resolve()
    if session_path == Path("sessions/telethon-user.session").resolve() or not session_path.is_file():
        pytest.fail("TEST_TELEGRAM_USER_SESSION must point to a separate, authorized Telethon session file")

    client = TelegramClient(
        str(session_path),
        int(_env_or_skip("TELEGRAM_API_ID")),
        _env_or_skip("TELEGRAM_API_HASH"),
    )
    try:
        await client.connect()
        if not await client.is_user_authorized():
            pytest.fail("The test user session is not authorized")
        yield client
    finally:
        await client.disconnect()
