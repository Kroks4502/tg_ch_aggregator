import logging
from copy import copy
from unittest.mock import MagicMock, Mock

import pytest
from _pytest.logging import LogCaptureFixture
from pytest_mock import MockerFixture

from plugins.user.sources_monitoring.common import blocking_messages
from plugins.user.sources_monitoring.new_message import handle_new_messages

from .utils import (
    default_new_message_log_asserts,
    history_new_message_asserts,
    history_with_category_asserts,
    setup_check_regex_alert,
    setup_filtered,
    setup_history_save,
    setup_json_loads,
    setup_repeated,
    setup_source,
)


@pytest.mark.asyncio
async def test_media_group_message(
    mocker: MockerFixture,
    caplog: LogCaptureFixture,
    client: Mock,
    media_group_message: Mock,
):
    """
    Тест обработки медиа-группы через handle_new_messages.
    В Telethon-версии AlbumCollector собирает все сообщения альбома,
    затем вызывает handle_new_messages([msg1, msg2, ...]).
    """
    caplog.set_level(logging.DEBUG)

    setup_json_loads(mocker)
    mock_source = setup_source(mocker)
    mock_repeated = setup_repeated(mocker, None)
    mock_filtered = setup_filtered(mocker, None)
    setup_check_regex_alert(mocker)

    mock_new_media_group_messages = mocker.patch(
        "plugins.user.sources_monitoring.new_message.new_media_group_messages",
        return_value=[MagicMock(id=10, grouped_id=456), MagicMock(id=11, grouped_id=456)],
    )

    mock_history_save = setup_history_save(mocker)

    # В Telethon-архитектуре handle_new_messages вызывается с полным списком сообщений альбома
    ###
    second_message = copy(media_group_message)
    second_message.id = 1
    album = [media_group_message, second_message]
    await handle_new_messages(client=client, source_messages=album)
    ###

    # Telethon: new_media_group_messages(client, messages, source) — позиционно
    mock_new_media_group_messages.assert_called_once_with(
        client,
        album,
        mock_source,
    )
    mock_repeated.assert_called()
    mock_filtered.assert_called()
    mock_history_save.assert_called()
    # Telethon: send_read_acknowledge заменяет read_chat_history
    client.send_read_acknowledge.assert_called_once()

    assert mock_history_save.call_count == 2 * len(album)
    for call, source_message, copied_message in zip(
        mock_history_save.call_args_list[len(album) :], album, mock_new_media_group_messages.return_value, strict=True
    ):
        history = call.args[0]
        history_new_message_asserts(history=history, input_source=mock_source, input_message=source_message)
        history_with_category_asserts(history=history, input_source=mock_source, mock_category_msg=copied_message)

    assert len(blocking_messages.get(key=media_group_message.chat.id)) == 0

    assert "Источник 0 отправил сообщение 0 (album=True)" in caplog.text
    default_new_message_log_asserts(caplog=caplog, block_id=media_group_message.grouped_id)


async def test_partial_album_keeps_unmapped_items_pending(mocker, client, media_group_message):
    from types import SimpleNamespace

    from common.db_json_fields import PENDING_PUBLICATION

    setup_source(mocker)
    setup_repeated(mocker, None)
    setup_filtered(mocker, None)
    alerts = setup_check_regex_alert(mocker)
    mocker.patch(
        "plugins.user.sources_monitoring.new_message.new_media_group_messages",
        return_value=[
            None,
            SimpleNamespace(id=11, grouped_id=456, date=None, message="Mapped", media=None, chat_id=-10010),
        ],
    )
    history_save = setup_history_save(mocker)
    second_message = copy(media_group_message)
    second_message.id = 1

    await handle_new_messages(client, [media_group_message, second_message])

    unmapped, mapped = [call.args[0] for call in history_save.call_args_list[-2:]]
    assert unmapped.source_message_id == media_group_message.id
    assert unmapped.category_message_id is None
    assert unmapped.data[PENDING_PUBLICATION] is True
    assert mapped.source_message_id == second_message.id
    assert mapped.category_message_id == 11
    assert PENDING_PUBLICATION not in mapped.data
    alerts.assert_awaited_once()
    client.send_read_acknowledge.assert_not_awaited()


async def test_publications_to_same_category_do_not_interleave(mocker, client, media_group_message, message):
    import asyncio
    from types import SimpleNamespace

    from plugins.user.sources_monitoring import new_message as monitoring

    setup_source(mocker).category_id = -10010
    setup_repeated(mocker, None)
    setup_filtered(mocker, None)
    setup_check_regex_alert(mocker)
    album_started = asyncio.Event()
    release_album = asyncio.Event()
    single_reserved = asyncio.Event()

    def category_message(message_id, grouped_id=None):
        return SimpleNamespace(id=message_id, grouped_id=grouped_id, date=None, message="", media=None, chat_id=-10010)

    async def publish_album(*_args):
        album_started.set()
        await release_album.wait()
        return [category_message(15, 42), category_message(16, 42)]

    async def save_history(rows):
        if any(row.source_message_id == message.id for row in rows):
            single_reserved.set()

    mocker.patch.object(monitoring, "_save_history", side_effect=save_history)
    mocker.patch.object(monitoring, "new_media_group_messages", side_effect=publish_album)
    publish_single = mocker.patch.object(monitoring, "new_one_message", return_value=category_message(17))
    second_item = copy(media_group_message)
    media_group_message.id, second_item.id, message.id = 10, 11, 12

    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(handle_new_messages(client, [media_group_message, second_item]))
        try:
            await asyncio.wait_for(album_started.wait(), timeout=1)
            tasks.create_task(handle_new_messages(client, [message]))
            await asyncio.wait_for(single_reserved.wait(), timeout=1)
            publish_single.assert_not_awaited()
        finally:
            release_album.set()

    publish_single.assert_awaited_once()
