from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from telethon.errors import MessageIdInvalidError

from common.db_json_fields import PENDING_PUBLICATION
from models import MessageHistory
from plugins.user.sources_monitoring import deleted_messages as deletion


@pytest.mark.parametrize("chat_id", [None, -10002])
async def test_delete_ignores_events_outside_active_sources(mocker, chat_id):
    mocker.patch.object(deletion, "_get_active_source_ids", return_value={-10001})
    session_factory = mocker.patch.object(deletion, "AsyncSessionLocal")

    await deletion.on_deleted_messages(SimpleNamespace(chat_id=chat_id, deleted_ids=[5]))

    session_factory.assert_not_called()


@pytest.mark.parametrize(
    "category_message_id, telegram_error, error_name",
    [
        (55, None, None),
        (None, None, "MessageNotOnCategoryError"),
        (55, MessageIdInvalidError(request=None), "MessageBadRequestError"),
    ],
)
async def test_delete_updates_history_according_to_outcome(mocker, category_message_id, telegram_error, error_name):
    history = MessageHistory(
        category_id=-10010,
        category_message_id=category_message_id,
        data={"original": {}, PENDING_PUBLICATION: True},
    )
    db = mocker.patch.object(deletion, "AsyncSessionLocal").return_value.__aenter__.return_value
    db.scalar = AsyncMock(return_value=history)
    db.add = Mock()
    client = SimpleNamespace(delete_messages=AsyncMock(side_effect=telegram_error))
    mocker.patch.object(deletion, "_get_active_source_ids", return_value={-10001})

    await deletion.on_deleted_messages(SimpleNamespace(chat_id=-10001, deleted_ids=[5], client=client))

    assert history.deleted_at is not None
    assert PENDING_PUBLICATION not in history.data
    assert history.data["original"] == {}
    if category_message_id:
        client.delete_messages.assert_awaited_once_with(entity=-10010, message_ids=55)
    else:
        client.delete_messages.assert_not_awaited()
    if error_name:
        assert history.category_message_id == category_message_id
        assert history.data["last_message_with_error"]["exception"]["name"] == error_name
    else:
        assert history.category_message_id is None
        assert history.data["last_message_without_error"]["source"] == {"id": 5, "chat_id": -10001}
    db.add.assert_called_once_with(history)
    db.commit.assert_awaited_once()
