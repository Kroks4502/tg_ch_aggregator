from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from telethon import types
from telethon.errors import UserAlreadyParticipantError
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.tl.functions.messages import CheckChatInviteRequest, ImportChatInviteRequest

from models import Source
from plugins.bot.constants.text import ERROR_NOT_CHANNEL
from plugins.bot.handlers.source import add
from plugins.bot.menu import Menu

INVITE_HASH = "synthetic_invite"


@pytest.fixture
def channel():
    return types.Channel(
        id=123, title="Private channel", photo=types.ChatPhotoEmpty(), date=None, broadcast=True, access_hash=456
    )


@pytest.fixture
def client(mocker):
    client = AsyncMock()
    mocker.patch.object(add, "get_user_client", return_value=client)
    return client


@pytest.fixture
def save_source(mocker):
    save = mocker.patch.object(add, "_create_source")
    save.return_value.id = -1000000000123
    mocker.patch.object(add, "invalidate_active_source_cache")
    mocker.patch.object(add, "get_channel_formatted_link", return_value="Category")
    mocker.patch.object(add, "get_chat_info", return_value="Details")
    mocker.patch.object(add, "get_source_menu_success_text", return_value="Added")
    return save


def preview(*, broadcast):
    return types.ChatInvite(
        title="Invited chat",
        photo=types.PhotoEmpty(0),
        participants_count=1,
        color=0,
        channel=True,
        broadcast=broadcast,
        megagroup=not broadcast,
    )


@pytest.mark.parametrize("prefix", ["+", "joinchat/"])
async def test_add_private_channel_from_invite(prefix, channel, client, save_source):
    client.side_effect = [
        preview(broadcast=True),
        types.Updates(updates=[], users=[], chats=[channel], date=None, seq=0),
    ]

    result = await add.add_source_waiting_input(
        SimpleNamespace(text=f"https://t.me/{prefix}{INVITE_HASH}", forward_origin=None),
        Menu("/c/-10001/s/:add/", user_id=1),
    )

    assert result == "Added"
    assert client.await_args_list == [
        call(CheckChatInviteRequest(hash=INVITE_HASH)),
        call(ImportChatInviteRequest(hash=INVITE_HASH)),
    ]
    save_source.assert_awaited_once_with(channel, -10001)


@pytest.mark.parametrize("already_joined_during_check", [True, False])
async def test_private_channel_can_already_be_joined(channel, client, save_source, already_joined_during_check):
    already = types.ChatInviteAlready(channel)
    check = CheckChatInviteRequest(hash=INVITE_HASH)
    join = ImportChatInviteRequest(hash=INVITE_HASH)

    if already_joined_during_check:
        client.side_effect = [already]
        expected_calls = [call(check)]
    else:
        client.side_effect = [types.ChatInvitePeek(channel, expires=None), UserAlreadyParticipantError(join), already]
        expected_calls = [call(check), call(join), call(check)]

    await add.add_source_waiting_input(
        SimpleNamespace(text=f"https://t.me/+{INVITE_HASH}", forward_origin=None), Menu("/c/-10001/s/:add/", user_id=1)
    )

    assert client.await_args_list == expected_calls
    save_source.assert_awaited_once_with(channel, -10001)


@pytest.mark.parametrize("private", [True, False])
async def test_group_is_rejected_without_joining(private, channel, client, save_source):
    channel.broadcast = False
    channel.megagroup = True
    client.get_entity.return_value = channel
    client.return_value = preview(broadcast=False)
    link = f"https://t.me/+{INVITE_HASH}" if private else "https://t.me/synthetic_group"

    with pytest.raises(ValueError) as error:
        await add.add_source_waiting_input(
            SimpleNamespace(text=link, forward_origin=None), Menu("/c/-10001/s/:add/", user_id=1)
        )

    assert str(error.value) == ERROR_NOT_CHANNEL
    if private:
        client.assert_awaited_once_with(CheckChatInviteRequest(hash=INVITE_HASH))
    else:
        client.assert_not_awaited()
    save_source.assert_not_awaited()


async def test_public_channel_still_joins_by_username(channel, client, save_source):
    client.get_entity.return_value = channel

    await add.add_source_waiting_input(
        SimpleNamespace(text="https://t.me/synthetic_channel", forward_origin=None),
        Menu("/c/-10001/s/:add/", user_id=1),
    )

    client.get_entity.assert_awaited_once_with("synthetic_channel")
    assert isinstance(client.await_args.args[0], JoinChannelRequest)
    save_source.assert_awaited_once_with(channel, -10001)


@pytest.mark.parametrize("username", ["synthetic_channel", None])
async def test_add_source_from_forwarded_media(username, channel, client, save_source):
    from datetime import UTC, datetime

    from aiogram.types import Chat, Message, MessageOriginChannel

    channel_id = -1000000000123
    origin = MessageOriginChannel(
        date=datetime.now(UTC),
        chat=Chat(id=channel_id, type="channel", username=username),
        message_id=17,
    )
    message = Message(message_id=2, date=datetime.now(UTC), chat=Chat(id=1, type="private"), forward_origin=origin)
    client.get_entity.return_value = channel

    await add.add_source_waiting_input(message, Menu("/c/-10001/s/:add/", user_id=1))

    client.get_entity.assert_awaited_once_with(username or channel_id)
    assert isinstance(client.await_args.args[0], JoinChannelRequest)
    save_source.assert_awaited_once_with(channel, -10001)


async def test_forward_from_inaccessible_channel_asks_for_invite(client, save_source):
    from datetime import UTC, datetime

    from aiogram.types import Chat, MessageOriginChannel

    client.get_entity.side_effect = ValueError("Unknown peer")
    message = SimpleNamespace(
        forward_origin=MessageOriginChannel(
            date=datetime.now(UTC),
            chat=Chat(id=-1000000000123, type="channel"),
            message_id=17,
        ),
        text=None,
    )

    with pytest.raises(ValueError, match="ссылку-приглашение"):
        await add.add_source_waiting_input(message, Menu("/c/-10001/s/:add/", user_id=1))

    client.assert_not_awaited()
    save_source.assert_not_awaited()


async def test_add_source_by_numeric_channel_id(channel, client, save_source):
    client.get_entity.return_value = channel
    await add.add_source_waiting_input(
        SimpleNamespace(text="-1000000000123", forward_origin=None), Menu("/c/-10001/s/:add/", user_id=1)
    )
    client.get_entity.assert_awaited_once_with(-1000000000123)
    save_source.assert_awaited_once_with(channel, -10001)


async def test_duplicate_keeps_category_and_deleted_source_can_be_restored(channel, mocker):
    engine = create_engine("sqlite://")
    Source.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as db:
        session = mocker.patch.object(add, "AsyncSessionLocal").return_value.__aenter__.return_value
        session.scalar = AsyncMock(side_effect=db.scalar)
        session.commit = AsyncMock(side_effect=db.commit)

        source = await add._create_source(channel, -10001)
        channel.title = "Renamed channel"
        with pytest.raises(ValueError, match=add.ERROR_EXISTED_SOURCE):
            await add._create_source(channel, -10002)
        db.refresh(source)
        assert source.category_id == -10001
        assert source.title == "Private channel"

        source.is_deleted = True
        db.commit()
        restored = await add._create_source(channel, -10002)
        db.refresh(restored)
        assert restored.id == source.id
        assert restored.category_id == -10002
        assert restored.title == "Renamed channel"
        assert restored.is_deleted is False
