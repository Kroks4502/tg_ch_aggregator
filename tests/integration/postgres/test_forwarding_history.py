import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from aiogram.types import Chat, Message, MessageOriginChannel
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from telethon import types
from telethon.tl.functions.messages import EditMessageRequest

import db
from alembic import command
from common.db_json_fields import PENDING_PUBLICATION, DBJsonFieldEncoder
from filter_types import FilterType
from models import Category, Filter, MessageHistory, Source
from plugins.bot.handlers.option.check_post import check_post_waiting_input
from plugins.bot.menu import Menu
from plugins.user.sources_monitoring import deleted_messages, edited_message, new_message
from plugins.user.sources_monitoring.common import invalidate_active_source_cache
from plugins.user.utils.album_collector import AlbumCollector

SOURCE_ID = -1001234567890
CATEGORY_ID = -1002345678901
SOURCE_PEER = types.PeerChannel(1234567890)
CATEGORY_PEER = types.PeerChannel(2345678901)


@pytest.fixture
async def sessions(monkeypatch):
    url = os.getenv("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is not set")
    schema = f"test_forwarding_{uuid4().hex}"
    admin_engine = create_async_engine(url)
    try:
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_async_engine(
            url,
            connect_args={"server_settings": {"search_path": schema}},
            json_serializer=DBJsonFieldEncoder.json_dumper,
        )
        try:
            config = Config("alembic.ini", attributes={"configure_logger": False})

            def upgrade(connection):
                config.attributes["connection"] = connection
                command.upgrade(config, "head")

            async with engine.begin() as connection:
                await connection.run_sync(upgrade)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            monkeypatch.setattr(db, "_session_factory", factory)
            invalidate_active_source_cache()
            yield factory
        finally:
            invalidate_active_source_cache()
            await engine.dispose()
            async with admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    finally:
        await admin_engine.dispose()


@pytest.fixture
async def route(sessions):
    async with sessions() as session:
        session.add(Source(id=SOURCE_ID, title="Source", category=Category(id=CATEGORY_ID, title="Category")))
        await session.commit()


async def receive(client, message):
    collector = AlbumCollector()
    try:
        await new_message.on_new_message(
            SimpleNamespace(chat_id=message.chat_id, message=message, client=client),
            collector,
        )
    finally:
        await collector.close()


async def test_forward_edit_and_delete_persist_history(sessions, route):
    category_input = types.InputPeerChannel(2345678901, 1)
    now = datetime.now(UTC)
    forwarded = Message(
        message_id=1,
        date=now,
        chat=Chat(id=42, type="private"),
        forward_origin=MessageOriginChannel(date=now, chat=Chat(id=SOURCE_ID, type="channel"), message_id=10),
    )
    menu = Menu("/o/:check_post/", user_id=42)

    client = AsyncMock()
    client.get_input_entity.return_value = category_input
    client.send_message.return_value = types.Message(id=20, peer_id=CATEGORY_PEER, date=now, message="Original")
    message = types.Message(id=10, peer_id=SOURCE_PEER, date=now, message="Original")

    async def read_history():
        async with sessions() as session:
            result = await session.scalars(select(MessageHistory))
            return result.one()

    await receive(client, message)
    client.send_message.assert_awaited_once()
    assert client.send_message.call_args.kwargs["entity"] == CATEGORY_ID
    history = await read_history()
    assert (history.source_id, history.source_message_id) == (SOURCE_ID, 10)
    assert (history.category_id, history.category_message_id) == (CATEGORY_ID, 20)
    assert "Original" in history.data["first_message"]["source"]["text"]
    assert PENDING_PUBLICATION not in history.data
    status = await check_post_waiting_input(forwarded, menu)
    assert "https://t.me/c/2345678901/20" in status

    updated_at = now + timedelta(seconds=1)
    update = types.Message(id=10, peer_id=SOURCE_PEER, date=now, edit_date=updated_at, message="Updated")
    await edited_message.on_edited_message(
        SimpleNamespace(chat_id=SOURCE_ID, message=update, client=client), AlbumCollector()
    )
    request = client.await_args.args[0]
    assert isinstance(request, EditMessageRequest)
    assert (request.peer, request.id) == (category_input, 20)
    assert "Updated" in request.message
    history = await read_history()
    assert history.edited_at == updated_at
    assert "Updated" in history.data["last_message_without_error"]["category"]["text"]

    await deleted_messages.on_deleted_messages(SimpleNamespace(chat_id=SOURCE_ID, deleted_ids=[10], client=client))
    client.delete_messages.assert_awaited_once_with(entity=CATEGORY_ID, message_ids=20)
    history = await read_history()
    assert history.category_message_id is None
    assert history.deleted_at is not None
    assert history.data["last_message_without_error"]["source"] == {"id": 10, "chat_id": SOURCE_ID}

    assert "удалён в источнике" in await check_post_waiting_input(forwarded, menu)


async def test_filtered_and_unmonitored_posts_are_not_published(sessions, route):
    async with sessions() as session:
        rule = Filter(source_id=SOURCE_ID, pattern="blocked", type=FilterType.TEXT.value)
        session.add(rule)
        await session.commit()

    now = datetime.now(UTC)
    client = AsyncMock()
    await receive(client, types.Message(id=11, peer_id=SOURCE_PEER, date=now, message="blocked content"))
    await receive(client, types.Message(id=21, peer_id=CATEGORY_PEER, date=now, message="unmonitored"))

    client.send_message.assert_not_awaited()
    client.send_read_acknowledge.assert_awaited_once_with(SOURCE_ID, max_id=11)
    async with sessions() as session:
        history = (await session.scalars(select(MessageHistory))).one()
        assert history.source_message_id == 11
        assert history.filter_id == rule.id
        assert history.category_message_id is None
        assert "exception" in history.data["first_message"]
