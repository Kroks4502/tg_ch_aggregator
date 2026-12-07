import asyncio
from pathlib import Path

import pytest
import pytest_asyncio
from telethon import TelegramClient, types

from common.links import get_message_link
from tests.integration.conftest import _env_or_skip

from .common import MESSAGE_TIMEOUT, create_fingerprint, last_update_id, wait_for_message


@pytest_asyncio.fixture(loop_scope="session")
async def menu_user():
    session_path = Path(_env_or_skip("TEST_TELEGRAM_USER_SESSION")).expanduser().resolve()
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


async def _wait_for_reply(client, peer, after, check, step):
    try:
        async with asyncio.timeout(MESSAGE_TIMEOUT):
            while True:
                async for message in client.iter_messages(peer, min_id=after, limit=15):
                    if not message.out and check(message):
                        return message
                await asyncio.sleep(0.5)
    except TimeoutError:
        pytest.fail(f"Bot reply not received at step: {step}")


async def _wait_for_button(client, peer, after, data):
    def has_button(message):
        return any(button.data == data for row in message.buttons or [] for button in row)

    return await _wait_for_reply(client, peer, after, has_button, data.decode())


@pytest.mark.asyncio(loop_scope="session")
async def test_add_source_and_check_post_from_forward(menu_user, bot, source_channel, aggregator_channel):
    peer = await menu_user.get_input_entity(_env_or_skip("TEST_TELEGRAM_APP_BOT_USERNAME"))
    await menu_user.get_dialogs()  # Populate the peer cache for private channel IDs.
    source = await menu_user.get_input_entity(source_channel)

    # The existing test source can be added to its own category again.
    seed = await bot.send_message(source_channel, f"Source setup {create_fingerprint()}")
    menu_start = await menu_user.send_message(peer, "/start")
    category_path = f"/c/{aggregator_channel}/".encode()
    sources_path = category_path + b"s/"
    add_path = sources_path + b":add/"

    for data in (b"/c/", category_path, sources_path, add_path):
        menu = await _wait_for_button(menu_user, peer, menu_start.id, data)
        await menu.click(data=data)
    await _wait_for_reply(menu_user, peer, menu.id, lambda m: "перешли пост" in m.raw_text.lower(), "add source prompt")
    sent = await menu_user.forward_messages(peer, seed.message_id, from_peer=source)
    reply = await _wait_for_reply(menu_user, peer, sent.id, lambda m: m.raw_text.startswith(("✅", "❌")), "add source")
    assert "добавлен в категорию" in reply.raw_text, reply.raw_text

    offset = await last_update_id(bot)
    fingerprint = create_fingerprint()
    original = await bot.send_message(source_channel, fingerprint)
    published = await wait_for_message(bot, aggregator_channel, offset, lambda m: fingerprint in (m.text or ""))
    destination = get_message_link(aggregator_channel, published.message_id)

    menu_start = await menu_user.send_message(peer, "/start")
    menu = await _wait_for_button(menu_user, peer, menu_start.id, b"/o/")
    await menu.click(data=b"/o/")
    menu = await _wait_for_button(menu_user, peer, menu_start.id, b"/o/:check_post/")
    await menu.click(data=b"/o/:check_post/")
    await _wait_for_reply(menu_user, peer, menu.id, lambda m: "Перешли пост" in m.raw_text, "check post prompt")
    sent = await menu_user.forward_messages(peer, original.message_id, from_peer=source)
    reply = await _wait_for_reply(
        menu_user, peer, sent.id, lambda m: m.raw_text.startswith(("✅", "❌", "⚠")), "check post"
    )

    assert "был опубликован" in reply.raw_text, reply.raw_text
    assert any(
        isinstance(entity, types.MessageEntityTextUrl) and entity.url == destination for entity in reply.entities or []
    )
