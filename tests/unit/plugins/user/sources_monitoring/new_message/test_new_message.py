import logging
from unittest.mock import Mock

import pytest
from _pytest.logging import LogCaptureFixture
from pytest_mock import MockerFixture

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
async def test_new_message(
    mocker: MockerFixture,
    caplog: LogCaptureFixture,
    client: Mock,
    message: Mock,
):
    caplog.set_level(logging.DEBUG)

    setup_json_loads(mocker)
    mock_source = setup_source(mocker)
    mock_repeated = setup_repeated(mocker, None)
    mock_filtered = setup_filtered(mocker, None)
    setup_check_regex_alert(mocker)

    mock_new_one_message = mocker.patch("plugins.user.sources_monitoring.new_message.new_one_message")

    mock_new_one_message.return_value = Mock(id=10, grouped_id=None, date=None, edit_date=None)
    mock_history_save = setup_history_save(mocker)

    ###
    await handle_new_messages(client, [message])
    ###

    # Telethon: new_one_message(client, message, source) — с client как первым аргументом
    mock_new_one_message.assert_called_once_with(client, message, mock_source)
    mock_repeated.assert_called_once()
    mock_filtered.assert_called_once()
    mock_history_save.assert_called_once()

    history = mock_history_save.call_args.args[0]
    history_new_message_asserts(
        history=history,
        input_source=mock_source,
        input_message=message,
    )
    history_with_category_asserts(
        history=history,
        input_source=mock_source,
        mock_category_msg=mock_new_one_message.return_value,
    )
    assert len(history.data) == 1

    assert "Source 0 message 0 published to category" in caplog.text
    default_new_message_log_asserts(caplog=caplog)


async def test_native_poll_is_forwarded_and_tracked_in_rewrite_mode(mocker, client, message):
    from telethon.types import MessageMediaPoll

    from plugins.user.sources_monitoring import new_message as monitoring

    source = setup_source(mocker)
    source.is_rewrite = True
    message.media = MessageMediaPoll(poll=Mock(), results=Mock())
    message.message = ""
    setup_repeated(mocker, None)
    setup_filtered(mocker, None)
    setup_check_regex_alert(mocker)
    history_save = setup_history_save(mocker)
    published = Mock(id=42, grouped_id=None, date=None, edit_date=None, media=message.media, message="")
    forward = mocker.patch.object(monitoring, "forward_messages", return_value=[published])
    copy = mocker.patch.object(monitoring, "copy_message")

    await handle_new_messages(client, [message])

    forward.assert_awaited_once_with(
        client,
        target_chat_id=source.category_id,
        source_chat_id=message.chat_id,
        message_ids=[message.id],
        disable_notification=False,
    )
    copy.assert_not_awaited()
    history = history_save.call_args.args[0]
    assert history.category_message_id == 42
    assert history.category_message_rewritten is False


async def test_flood_wait_leaves_history_unwritten(mocker, client, message):
    from telethon.errors import FloodWaitError

    source = setup_source(mocker)
    source.is_rewrite = False
    setup_repeated(mocker, None)
    setup_filtered(mocker, None)
    save = setup_history_save(mocker)
    client.forward_messages = mocker.AsyncMock(side_effect=FloodWaitError(request=None, capture=65))

    with pytest.raises(FloodWaitError):
        await handle_new_messages(client, [message])

    client.forward_messages.assert_awaited_once()
    save.assert_not_called()
