import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from _pytest.fixtures import FixtureRequest
from _pytest.logging import LogCaptureFixture
from pytest_mock import MockerFixture

from plugins.user.sources_monitoring import edited_message, new_message
from plugins.user.utils.album_collector import AlbumCollector
from scheduler.jobs import processing_unread_messages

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

    assert "Source 0 message 0 updated in category" in caplog.text
    default_edited_message_log_asserts(caplog=caplog)


@pytest.mark.parametrize("change", ["none", "caption", "entities", "media", "legacy", "rejected"])
async def test_edit_compares_against_published_media(mocker, client, media_message, change):
    from telethon.errors import BadRequestError

    message = media_message
    message.message = "caption"
    old_media = {"document": {"id": 123}, "spoiler": False}
    new_media = {"document": {"id": 456}} if change in {"media", "rejected"} else old_media
    edited = {
        "media": new_media,
        "entities": [{"_": "MessageEntityBold", "offset": 0, "length": 7}] if change == "entities" else [],
    }
    published = {
        "media": old_media,
        "text": "old caption" if change in {"caption", "legacy"} else message.message,
        "entities": [],
    }
    snapshot = {**published, "media": None} if change == "legacy" else published
    history = SimpleNamespace(
        data={"last_message_without_error": {"category": snapshot}},
        category_message_id=10,
        category_message_rewritten=True,
        category_id=20,
        category_media_group_id=None,
    )
    setup_get_history_obj(mocker, history)
    setup_source(mocker)
    setup_filtered(mocker, return_value=None)
    mocker.patch.object(edited_message, "cleanup_message")
    mocker.patch.object(edited_message, "add_header")
    mocker.patch.object(edited_message, "cut_long_message")
    client.get_messages = AsyncMock(return_value=object())
    mocker.patch.object(
        edited_message, "tl_message_to_dict", side_effect=lambda msg: edited if msg is message else published
    )
    input_media = mocker.patch.object(edited_message, "get_input_media_for_album")
    edit = mocker.patch.object(edited_message, "edit_message_with_entities")
    if change == "rejected":
        edit.side_effect = BadRequestError(None, "MEDIA_NEW_INVALID")

    await edited_message.edited_message(client, message)

    if change == "none":
        edit.assert_not_awaited()
    else:
        edit.assert_awaited_once()
        assert edit.await_args.kwargs["media"] is (
            input_media.return_value if change in {"media", "rejected"} else None
        )
    if change == "legacy":
        client.get_messages.assert_awaited_once_with(20, ids=10)
    if change == "rejected":
        assert history.data["last_message_with_error"]["exception"]
        assert history.data["last_message_without_error"]["category"] == published
    else:
        assert history.data["last_message_without_error"]["category"]["media"] == new_media
        edit.reset_mock()
        await edited_message.edited_message(client, message)
        edit.assert_not_awaited()


@pytest.mark.parametrize("phase", ["collecting", "publishing", "unread", "live_and_unread"])
async def test_album_caption_edit_waits_for_publication_history(mocker, client, media_group_message, phase):
    collector = AlbumCollector()
    collector.TIMEOUT = 0
    publication_started = asyncio.Event()
    finish_publication = asyncio.Event()
    original = media_group_message
    original.message = "Original caption"
    revision = SimpleNamespace(
        id=original.id,
        chat_id=original.chat_id,
        grouped_id=original.grouped_id,
        media=original.media,
        message="Edited caption",
        entities=[],
        edit_date=None,
    )
    media = {"photo": {"id": 123}}
    history = SimpleNamespace(
        data={"first_message": {"category": {"text": original.message, "media": media}}},
        category_message_rewritten=True,
        category_id=20,
        category_message_id=10,
        category_media_group_id=42,
    )
    session = setup_get_history_obj(mocker, None)
    setup_source(mocker)
    setup_filtered(mocker, return_value=None)

    async def publish(_client, _messages):
        publication_started.set()
        await finish_publication.wait()
        session.scalar.return_value = history

    publish_messages = mocker.patch.object(new_message, "_publish_new_messages", side_effect=publish)
    mocker.patch.object(new_message, "is_monitored_filter", return_value=True)
    mocker.patch.object(edited_message, "is_monitored_filter", return_value=True)
    mocker.patch.object(edited_message, "cleanup_message")
    mocker.patch.object(edited_message, "add_header")
    mocker.patch.object(edited_message, "cut_long_message")
    mocker.patch.object(edited_message, "tl_message_to_dict", return_value={"media": media, "text": revision.message})
    edit = mocker.patch.object(edited_message, "edit_message_with_entities")

    async with asyncio.TaskGroup() as tasks:
        try:
            if phase == "unread":
                tasks.create_task(new_message.handle_new_messages(client, [original]))
            else:
                await new_message.on_new_message(SimpleNamespace(client=client, message=original), collector)
            if phase != "collecting":
                await asyncio.wait_for(publication_started.wait(), timeout=1)

            tasks.create_task(
                edited_message.on_edited_message(SimpleNamespace(client=client, message=revision), collector)
            )
            await asyncio.sleep(0)
            await asyncio.wait_for(publication_started.wait(), timeout=1)
            session.scalar.assert_not_awaited()

            if phase == "live_and_unread":
                mocker.patch.object(processing_unread_messages, "_get_unread_message_groups", return_value=[[original]])
                await asyncio.wait_for(processing_unread_messages.processing_unread_messages_job(client), timeout=1)
                session.scalar.assert_not_awaited()
        finally:
            finish_publication.set()

    await collector.close()
    publish_messages.assert_awaited_once_with(client, [original])
    edit.assert_awaited_once_with(client, chat_id=20, msg_id=10, text=revision.message, entities=[], media=None)
    session.commit.assert_awaited_once()
    assert history.data["last_message_without_error"]["category"]["text"] == revision.message
