from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from telethon import TelegramClient, types

from plugins.user.utils.telethon_helpers import copy_message, send_album_with_entities, set_msg_text, tl_message_to_dict


@pytest.mark.asyncio
async def test_copy_uses_updated_text_and_treats_link_preview_as_text(mocker):
    client = TelegramClient(None, 1, "test")
    message = types.Message(
        id=1,
        peer_id=types.PeerChannel(123),
        message="Original",
        entities=[types.MessageEntityBold(0, 8)],
        media=types.MessageMediaWebPage(types.WebPageEmpty(1)),
    )
    message._finish_init(client, {}, None)
    assert message.text == "**Original**"
    entity = types.MessageEntityItalic(0, 7)
    set_msg_text(message, "Updated", [entity])

    send_message = mocker.patch.object(client, "send_message", new_callable=AsyncMock)
    await copy_message(client, -1000000000123, message)

    assert send_message.await_args.kwargs["message"] == "Updated"
    assert send_message.await_args.kwargs["formatting_entities"] == [entity]
    assert send_message.await_args.kwargs["link_preview"] is False


@pytest.mark.asyncio
async def test_album_response_maps_each_item_in_request_order(mocker):
    peer = types.InputPeerChannel(123, 456)
    date = datetime.now(UTC)

    class AlbumClient(TelegramClient):
        async def __call__(self, request):
            updates = []
            for index, item in reversed(list(enumerate(request.multi_media, start=10))):
                message = types.Message(id=index, peer_id=types.PeerChannel(123), date=date, message=item.message)
                updates.append(types.UpdateNewChannelMessage(message, pts=0, pts_count=0))
                updates.append(types.UpdateMessageID(id=index, random_id=item.random_id))
            return types.Updates(updates=updates, users=[], chats=[], date=date, seq=0)

    client = AlbumClient(None, 1, "test")
    mocker.patch.object(client, "get_input_entity", return_value=peer)
    messages = [
        types.Message(
            id=index,
            peer_id=types.PeerChannel(123),
            message=caption,
            media=types.MessageMediaPhoto(photo=types.PhotoEmpty(index)),
        )
        for index, caption in enumerate(("First", "Second"), start=1)
    ]

    sent = await send_album_with_entities(client, -1000000000123, messages)

    assert [(message.id, message.message) for message in sent] == [(10, "First"), (11, "Second")]


async def test_copy_preserves_formatted_quote(mocker):
    class ReplyClient(TelegramClient):
        async def __call__(self, request):
            assert request.reply_to.reply_to_msg_id == 42
            assert request.reply_to.quote_text == "quote"
            assert request.reply_to.quote_entities == [types.MessageEntityBold(0, 5)]
            return "updates"

    client = ReplyClient(None, 1, "test")
    peer = types.InputPeerChannel(123, 456)
    mocker.patch.object(client, "get_input_entity", return_value=peer)
    mocker.patch.object(client, "_get_response_message", return_value="published")
    message = types.Message(id=1, peer_id=types.PeerChannel(123), message="reply")
    reply = types.InputReplyToMessage(42, quote_text="quote", quote_entities=[types.MessageEntityBold(0, 5)])

    assert await copy_message(client, -1000000000123, message, reply_to=reply) == "published"


def test_history_snapshot_includes_entities_and_reply_metadata():
    message = types.Message(
        id=1,
        peer_id=types.PeerChannel(123),
        message="reply",
        entities=[types.MessageEntityBold(0, 5)],
        reply_to=types.MessageReplyHeader(reply_to_msg_id=42),
    )

    snapshot = tl_message_to_dict(message)

    assert snapshot["text"] == "reply"
    assert snapshot["entities"][0]["length"] == 5
    assert snapshot["reply_to"]["reply_to_msg_id"] == 42
