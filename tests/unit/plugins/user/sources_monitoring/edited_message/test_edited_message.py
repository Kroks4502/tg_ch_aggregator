import logging
from unittest.mock import Mock

import pytest
from _pytest.fixtures import FixtureRequest
from _pytest.logging import LogCaptureFixture
from pytest_mock import MockerFixture

from plugins.user.sources_monitoring import edited_message

from .utils import (
    default_edited_message_log_asserts,
    setup_filtered,
    setup_get_history_obj,
    setup_json_loads,
    setup_source,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["message", "media_message", "media_group_message"])
async def test_edited_message(
    mocker: MockerFixture,
    caplog: LogCaptureFixture,
    client: Mock,
    msg: str,
    request: FixtureRequest,
):
    message = request.getfixturevalue(msg)

    caplog.set_level(logging.DEBUG)

    mock_session = setup_get_history_obj(mocker)
    setup_source(mocker)
    setup_filtered(mocker, return_value=None)

    mocker.patch("plugins.user.sources_monitoring.edited_message.cleanup_message")
    mocker.patch("plugins.user.sources_monitoring.edited_message.add_header")
    mocker.patch("plugins.user.sources_monitoring.edited_message.cut_long_message")
    # Мокаем DB-запрос для медиа-группы
    mocker.patch(
        "plugins.user.sources_monitoring.edited_message._is_text_in_mediagroup",
        return_value=False,
    )

    # Telethon-версия: edit_message_with_entities заменяет EditMessageMedia + edit_message_text
    mock_edit = mocker.patch("plugins.user.sources_monitoring.edited_message.edit_message_with_entities")
    mocker.patch("plugins.user.sources_monitoring.edited_message.get_input_media_for_album")

    setup_json_loads(mocker)

    ###
    await edited_message.edited_message(client=client, message=message)
    ###

    mock_edit.assert_called_once()
    mock_session.scalar.assert_called_once()
    mock_history_obj = mock_session.scalar.return_value
    assert mock_history_obj.edited_at == message.edit_date
    category = mock_history_obj.data["last_message_without_error"]["category"]
    assert category["text"] == (message.message or None)
    assert category["id"] == mock_history_obj.category_message_id
    mock_session.add.assert_called_once_with(mock_history_obj)

    assert "Источник 0 изменил сообщение 0 → обновлено в категории" in caplog.text
    default_edited_message_log_asserts(caplog=caplog)
