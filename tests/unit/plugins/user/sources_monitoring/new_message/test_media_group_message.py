import logging
from copy import copy
from unittest.mock import MagicMock, Mock

import pytest
from _pytest.logging import LogCaptureFixture
from pytest_mock import MockerFixture

from plugins.user.sources_monitoring.new_message import PublicationOutcomeUnknownError, handle_new_messages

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
    Воркер передаёт все части альбома одним вызовом.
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

    assert mock_history_save.call_count == len(album)
    for call, source_message, copied_message in zip(
        mock_history_save.call_args_list, album, mock_new_media_group_messages.return_value, strict=True
    ):
        history = call.args[0]
        history_new_message_asserts(history=history, input_source=mock_source, input_message=source_message)
        history_with_category_asserts(history=history, input_source=mock_source, mock_category_msg=copied_message)

    assert "Source 0 posted message 0 (album=True)" in caplog.text
    default_new_message_log_asserts(caplog=caplog)


async def test_partial_album_only_records_confirmed_messages(mocker, client, media_group_message):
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

    with pytest.raises(PublicationOutcomeUnknownError):
        await handle_new_messages(client, [media_group_message, second_message])

    history_save.assert_called_once()
    mapped = history_save.call_args.args[0]
    assert mapped.source_message_id == second_message.id
    assert mapped.category_message_id == 11
    assert PENDING_PUBLICATION not in mapped.data
    alerts.assert_awaited_once()
