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


async def test_durable_delivery_deduplicates_and_processes_a_full_message_lifecycle(sessions, route, mocker):
    from telethon import TelegramClient

    from models import TelegramOutbox
    from plugins.user.delivery import queue, worker

    now = datetime.now(UTC)
    client = TelegramClient(None, 123, "test")
    mocker.patch.object(client, "get_input_entity", return_value=types.InputPeerChannel(2345678901, 1))
    send = mocker.patch.object(
        client, "send_message", return_value=types.Message(id=20, peer_id=CATEGORY_PEER, date=now, message="Original")
    )
    edit = mocker.patch.object(worker, "edited_message", wraps=worker.edited_message)
    telegram_edit = mocker.patch.object(TelegramClient, "__call__", autospec=True)
    remove = mocker.patch.object(client, "delete_messages")
    acknowledge = mocker.patch.object(client, "send_read_acknowledge")

    original = types.Message(id=10, peer_id=SOURCE_PEER, date=now, message="Original")
    revision = types.Message(
        id=10, peer_id=SOURCE_PEER, date=now, edit_date=now + timedelta(seconds=1), message="Edited"
    )
    await queue.enqueue(SOURCE_ID, "edit", [revision])
    assert await worker.process_one(client)
    edit.assert_not_awaited()

    await queue.enqueue(SOURCE_ID, "new", [original])
    await queue.enqueue(SOURCE_ID, "new", [original])
    claimed, _ = await worker._claim_command()
    assert claimed.kind == "new"
    await worker._recover_interrupted_commands()
    assert await worker.process_one(client)
    send.assert_awaited_once()
    acknowledge.assert_not_awaited()

    async with sessions() as session:
        commands = (await session.scalars(select(TelegramOutbox).order_by(TelegramOutbox.id))).all()
        assert [command.status for command in commands] == ["pending", "done"]
        commands[0].available_at = now
        await session.commit()

    assert await worker.process_one(client)
    edit.assert_awaited_once()
    assert "Edited" in telegram_edit.await_args.args[1].message

    await queue.enqueue(SOURCE_ID, "delete", deleted_ids=[10])
    assert await worker.process_one(client)
    remove.assert_awaited_once_with(entity=CATEGORY_ID, message_ids=20)

    await queue.enqueue(SOURCE_ID, "ack", deleted_ids=[10])
    assert await worker.process_one(client)
    acknowledge.assert_awaited_once_with(SOURCE_ID, max_id=10)

    async with sessions() as session:
        commands = (await session.scalars(select(TelegramOutbox).order_by(TelegramOutbox.id))).all()
        assert all(command.status == "done" for command in commands)
        assert len(commands) == 4
        for command in commands:
            command.finished_at = now - timedelta(days=8)
        commands[-1].status = "sending"
        await session.commit()

    await worker._recover_interrupted_commands()
    assert not await worker.process_one(client)
    await queue.cleanup_delivery_queue()
    async with sessions() as session:
        remaining = (await session.scalars(select(TelegramOutbox))).one()
        assert remaining.status == "reconcile"
        assert (remaining.kind, remaining.message_id) == ("ack", 10)


async def test_live_and_unread_album_parts_share_one_delivery_batch(sessions, route):
    from models import TelegramOutbox
    from plugins.user.delivery import queue, worker

    now = datetime.now(UTC)
    first = types.Message(id=10, peer_id=SOURCE_PEER, date=now, message="First", grouped_id=123)
    second = types.Message(id=11, peer_id=SOURCE_PEER, date=now, message="Second", grouped_id=123)
    third = types.Message(id=12, peer_id=SOURCE_PEER, date=now, message="Third", grouped_id=123)
    await queue.enqueue(SOURCE_ID, "new", [first])
    await queue.enqueue_unread_batch(SOURCE_ID, [first, second])
    await queue.release_unread_scan()

    async with sessions() as session:
        events = (await session.scalars(select(TelegramOutbox).order_by(TelegramOutbox.message_id))).all()
        assert [(event.message_id, event.group_id) for event in events] == [(10, 123), (11, 123)]
        for event in events:
            event.available_at = now
        await session.commit()

    claimed, events = await worker._claim_command()
    assert [event.message_id for event in events] == [10, 11]
    assert claimed.event_ids == tuple(event.id for event in events)
    assert all(event.status == "running" for event in events)

    await worker._set_command(claimed, "pending", delay=timedelta(minutes=1))
    await queue.enqueue(SOURCE_ID, "new", [third])
    assert await worker._claim_command() == (None, [])

    async with sessions() as session:
        events = (await session.scalars(select(TelegramOutbox))).all()
        assert len({event.available_at for event in events}) == 1
        for event in events:
            event.available_at = now
        await session.commit()

    claimed_again, events = await worker._claim_command()
    assert [event.message_id for event in events] == [10, 11, 12]
    assert claimed_again.attempts == 2
    assert claimed_again.id == claimed.id

    await worker._recover_interrupted_commands()
    reclaimed, events = await worker._claim_command()
    assert reclaimed.event_ids == claimed_again.event_ids
    await worker._set_command(reclaimed, "sending")
    await worker._recover_interrupted_commands()
    assert await worker._claim_command() == (None, [])

    async with sessions() as session:
        events = (await session.scalars(select(TelegramOutbox))).all()
        assert {event.status for event in events} == {"reconcile"}


@pytest.mark.parametrize("first_delivery", ["done", "reconcile"])
async def test_part_arriving_after_album_claim_is_kept_for_reconciliation(sessions, route, mocker, first_delivery):
    from models import TelegramOutbox
    from plugins.user.delivery import queue, worker

    now = datetime.now(UTC)
    first = types.Message(id=10, peer_id=SOURCE_PEER, date=now, message="First", grouped_id=123)
    late = types.Message(id=11, peer_id=SOURCE_PEER, date=now, message="Late", grouped_id=123)
    await queue.enqueue(SOURCE_ID, "new", [first])
    async with sessions() as session:
        event = (await session.scalars(select(TelegramOutbox))).one()
        event.available_at = now
        await session.commit()

    claimed, _ = await worker._claim_command()
    await queue.enqueue(SOURCE_ID, "new", [late])
    await worker._set_command(claimed, first_delivery)
    async with sessions() as session:
        late_event = (await session.scalars(select(TelegramOutbox).where(TelegramOutbox.message_id == 11))).one()
        late_event.available_at = now
        await session.commit()

    publish = mocker.patch.object(worker, "handle_new_messages")
    assert await worker.process_one(AsyncMock())
    publish.assert_not_awaited()
    async with sessions() as session:
        late_event = (await session.scalars(select(TelegramOutbox).where(TelegramOutbox.message_id == 11))).one()
        assert late_event.status == "reconcile"
        assert "Late parts for album 123" in late_event.last_error
        assert late_event.finished_at is None


async def test_ack_waits_for_pending_publication_but_can_pass_reconciliation(sessions, route):
    from models import TelegramOutbox
    from plugins.user.delivery import queue, worker

    now = datetime.now(UTC)
    message = types.Message(id=10, peer_id=SOURCE_PEER, date=now, message="Original")
    await queue.enqueue(SOURCE_ID, "new", [message])
    publication, _ = await worker._claim_command()
    await worker._set_command(publication, "pending", delay=timedelta(minutes=1))
    await queue.enqueue(SOURCE_ID, "ack", deleted_ids=[20])

    client = AsyncMock()
    assert await worker.process_one(client)
    client.send_read_acknowledge.assert_not_awaited()
    async with sessions() as session:
        rows = (await session.scalars(select(TelegramOutbox).order_by(TelegramOutbox.id))).all()
        rows[0].status = "reconcile"
        rows[1].available_at = now
        await session.commit()

    assert await worker.process_one(client)
    client.send_read_acknowledge.assert_awaited_once_with(SOURCE_ID, max_id=20)
    await queue.cleanup_delivery_queue()
    async with sessions() as session:
        states = (await session.scalars(select(TelegramOutbox.status).order_by(TelegramOutbox.id))).all()
        assert states == ["reconcile", "done"]


async def test_flood_wait_reschedules_publication_without_duplicate_history(sessions, route, mocker):
    from telethon import TelegramClient
    from telethon.errors import FloodWaitError

    from models import TelegramOutbox
    from plugins.user.delivery import queue, worker

    now = datetime.now(UTC)
    client = TelegramClient(None, 123, "test")
    sent = types.Message(id=20, peer_id=CATEGORY_PEER, date=now, message="Original")
    send = mocker.patch.object(client, "send_message", side_effect=[FloodWaitError(request=None, capture=90), sent])
    message = types.Message(id=10, peer_id=SOURCE_PEER, date=now, message="Original")
    await queue.enqueue(SOURCE_ID, "new", [message])
    assert await worker.process_one(client)

    async with sessions() as session:
        assert (await session.scalars(select(MessageHistory))).all() == []
        event = (await session.scalars(select(TelegramOutbox))).one()
        assert event.status == "pending"
        assert event.available_at >= now + timedelta(seconds=90)
        event.available_at = now
        await session.commit()

    assert await worker.process_one(client)
    assert send.await_count == 2
    async with sessions() as session:
        history = (await session.scalars(select(MessageHistory))).one()
        assert (history.source_message_id, history.category_message_id) == (10, 20)
        assert PENDING_PUBLICATION not in history.data


async def test_delete_records_filtered_message_without_a_destination(sessions, route):
    from plugins.user.delivery import queue, worker

    now = datetime.now(UTC)
    async with sessions() as session:
        session.add(
            MessageHistory(
                source_id=SOURCE_ID,
                source_message_id=10,
                category_id=CATEGORY_ID,
                created_at=now,
                data={"first_message": {"exception": {"name": "MessageFilteredError"}}},
            )
        )
        await session.commit()

    await queue.enqueue(SOURCE_ID, "delete", deleted_ids=[10, 11])
    client = AsyncMock()
    assert await worker.process_one(client)
    assert await worker.process_one(client)
    client.delete_messages.assert_not_awaited()

    async with sessions() as session:
        history = (await session.scalars(select(MessageHistory))).one()
        assert history.source_message_id == 10
        assert history.deleted_at is not None


async def test_unread_scan_releases_all_sources_in_chronological_order(sessions, route):
    from sqlalchemy import update

    from models import TelegramOutbox
    from plugins.user.delivery import queue, worker

    now = datetime.now(UTC)
    other_peer = types.PeerChannel(1234567891)
    other_id = SOURCE_ID - 1
    async with sessions() as session:
        session.add(Source(id=other_id, title="Second source", category_id=CATEGORY_ID))
        await session.commit()

    recent = types.Message(id=11, peer_id=SOURCE_PEER, date=now, message="Newest")
    early = types.Message(id=21, peer_id=other_peer, date=now - timedelta(minutes=3), message="Oldest", grouped_id=42)
    tail = types.Message(id=22, peer_id=other_peer, date=now - timedelta(minutes=1), message="Part", grouped_id=42)
    middle = types.Message(id=12, peer_id=SOURCE_PEER, date=now - timedelta(minutes=2), message="Middle")

    # The first dialog is encountered before the other dialog with the older album.
    await queue.enqueue_unread_batch(SOURCE_ID, [middle, recent])
    await queue.enqueue_unread_ack(SOURCE_ID, recent.id)
    await queue.enqueue_unread_batch(other_id, [early, tail])
    assert await worker._claim_command() == (None, [])
    await queue.release_unread_scan()
    async with sessions() as session:
        await session.execute(update(TelegramOutbox).values(available_at=now))
        await session.commit()

    for expected in ([21, 22], [12], [11]):
        command, events = await worker._claim_command()
        assert [event.message_id for event in events] == expected
        await worker._set_command(command, "done")
    command, _ = await worker._claim_command()
    assert command.kind == "ack"
