import pytest
from aiogram import Bot

from plugins.user.utils.text_length import tg_len

from .common import (
    aggregator_header_title,
    aggregator_message_link,
    create_fingerprint,
    last_update_id,
    wait_for_message,
)


@pytest.mark.asyncio(loop_scope="session")
async def test_aggregator_message_header(
    bot: Bot,
    source_channel: int,
    aggregator_channel: int,
) -> None:
    offset = await last_update_id(bot)
    text = create_fingerprint()

    message = await bot.send_message(source_channel, text)
    forwarded = await wait_for_message(
        bot,
        aggregator_channel,
        offset,
        lambda m: m.text is not None and text in m.text,
    )

    header = await aggregator_header_title(bot, source_channel)
    link = aggregator_message_link(message)

    assert forwarded.text == f"{header}\n\n{text}"

    assert forwarded.entities is not None
    assert len(forwarded.entities) == 2

    by_type = {entity.type: entity for entity in forwarded.entities}
    assert by_type["text_link"].offset == 0
    assert by_type["text_link"].length == tg_len(header)
    assert by_type["text_link"].url == link

    assert by_type["bold"].offset == 0
    assert by_type["bold"].length == tg_len(header)
