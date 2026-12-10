import logging
from unittest.mock import Mock

import pytest
from _pytest.logging import LogCaptureFixture
from pytest_mock import MockerFixture

from plugins.user.sources_monitoring.common import blocking_messages
from plugins.user.sources_monitoring.new_message import new_message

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
    await new_message(client=client, message=message)
    ###

    # Telethon: new_one_message(client, message, source) — с client как первым аргументом
    mock_new_one_message.assert_called_once_with(client, message, mock_source)
    mock_repeated.assert_called_once()
    mock_filtered.assert_called_once()
    assert mock_history_save.call_count == 2
    # Telethon: send_read_acknowledge заменяет read_chat_history
    client.send_read_acknowledge.assert_called_once()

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

    assert len(blocking_messages.get(key=message.chat.id)) == 0

    assert "Источник 0 отправил сообщение 0 → категория" in caplog.text
    default_new_message_log_asserts(caplog=caplog)


@pytest.mark.asyncio
async def test_commit_failure_after_send_leaves_reservation_and_blocks_retry(mocker, client, message):
    from copy import deepcopy

    from common.db_json_fields import PENDING_PUBLICATION
    from plugins.user.sources_monitoring import new_message as monitoring

    setup_source(mocker)
    setup_filtered(mocker, None)
    setup_check_regex_alert(mocker)
    session = monitoring.AsyncSessionLocal.return_value.__aenter__.return_value
    stored = {}

    def commit():
        if stored:
            raise RuntimeError("database unavailable after publication")
        history = session.add.call_args.args[0]
        stored.update(deepcopy(history.data))
        assert stored[PENDING_PUBLICATION] is True

    def lookup(_statement):
        result = Mock()
        result.one_or_none.return_value = (1, stored[PENDING_PUBLICATION]) if stored else None
        return result

    session.commit.side_effect = commit
    session.execute.side_effect = lookup
    publish = mocker.patch.object(monitoring, "new_one_message")
    publish.return_value = Mock(id=10, grouped_id=None, date=None, edit_date=None)

    with pytest.raises(RuntimeError, match="database unavailable"):
        await monitoring.new_message(client, message)

    assert stored[PENDING_PUBLICATION] is True
    assert "category" not in stored["first_message"]
    assert not blocking_messages.get(message.chat_id)
    await monitoring.new_message(client, message)

    publish.assert_awaited_once()
    client.send_read_acknowledge.assert_not_awaited()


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

    await new_message(client=client, message=message)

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
    client.send_read_acknowledge.assert_awaited_once_with(message.chat_id, max_id=message.id)


@pytest.mark.parametrize("interrupted", [False, True])
async def test_flood_wait_retries_publication_or_clears_reservation_on_shutdown(mocker, client, message, interrupted):
    from asyncio import CancelledError

    from telethon.errors import FloodWaitError

    from common.db_json_fields import PENDING_PUBLICATION
    from plugins.user.utils import telethon_helpers

    source = setup_source(mocker)
    source.is_rewrite = False
    setup_repeated(mocker, None)
    setup_filtered(mocker, None)
    setup_check_regex_alert(mocker)
    save = setup_history_save(mocker)
    sent = Mock(id=42, grouped_id=None, date=None, edit_date=None)
    client.forward_messages = mocker.AsyncMock(side_effect=[FloodWaitError(request=None, capture=65), [sent]])

    async def wait(seconds):
        assert seconds == 65
        assert save.call_args.args[0].data[PENDING_PUBLICATION] is True
        client.send_read_acknowledge.assert_not_awaited()
        if interrupted:
            raise CancelledError

    delay = mocker.patch.object(telethon_helpers.asyncio, "sleep", side_effect=wait)

    if interrupted:
        with pytest.raises(CancelledError):
            await new_message(client, message)
        assert client.forward_messages.await_count == 1
        client.send_read_acknowledge.assert_not_awaited()
    else:
        await new_message(client, message)
        assert client.forward_messages.await_count == 2
        assert client.forward_messages.await_args_list[0] == client.forward_messages.await_args_list[1]
        assert save.call_args.args[0].category_message_id == 42
        client.send_read_acknowledge.assert_awaited_once()

    delay.assert_awaited_once_with(65)
    assert PENDING_PUBLICATION not in save.call_args.args[0].data
    assert not blocking_messages.get(message.chat_id)
