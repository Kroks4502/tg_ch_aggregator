import asyncio
import os

import pytest
from telethon import types

from common.links import get_message_link

from .common import MESSAGE_TIMEOUT, create_fingerprint, last_update_id, wait_for_message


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


@pytest.mark.telegram_menu
@pytest.mark.asyncio(loop_scope="session")
async def test_add_source_and_check_post_from_forward(telegram_user, bot, source_channel, aggregator_channel):
    if telegram_user is None:
        pytest.skip("TEST_TELEGRAM_USER_SESSION is not set")
    menu_user = telegram_user
    username = os.getenv("TEST_TELEGRAM_APP_BOT_USERNAME")
    if not username:
        pytest.skip("TEST_TELEGRAM_APP_BOT_USERNAME is not set")
    peer = await menu_user.get_input_entity(username)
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
