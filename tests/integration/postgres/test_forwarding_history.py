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
from telethon import TelegramClient, events, types
from telethon.tl.functions.messages import EditMessageRequest, SendMessageRequest

import db
from alembic import command
from clients import UserTelegramClient
from common.db_json_fields import PENDING_PUBLICATION, DBJsonFieldEncoder
from filter_types import FilterType
from models import Category, Filter, MessageHistory, Source
from plugins.bot.handlers.option.check_post import check_post_waiting_input
from plugins.bot.menu import Menu
from main import _register_telethon_handlers
from plugins.user.delivery import queue, worker
from plugins.user.sources_monitoring.common import invalidate_active_source_cache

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


async def receive(client, event_type, **fields):
    handlers = [handler for handler, builder in client.list_event_handlers() if type(builder) is event_type]
    assert len(handlers) == 1
    await handlers[0](SimpleNamespace(**fields))
    return await worker.process_one(client)


async def test_forward_edit_and_delete_persist_history(sessions, route, mocker):
    category_input = types.InputPeerChannel(2345678901, 1)
    now = datetime.now(UTC).replace(microsecond=0)
    forwarded = Message(
        message_id=1,
        date=now,
        chat=Chat(id=42, type="private"),
        forward_origin=MessageOriginChannel(date=now, chat=Chat(id=SOURCE_ID, type="channel"), message_id=10),
    )
    menu = Menu("/o/:check_post/", user_id=42)

    client = UserTelegramClient(None, 123, "test")
    _register_telethon_handlers(client)
    mocker.patch.object(client, "get_input_entity", return_value=category_input)
    send = mocker.patch.object(
        client, "send_message", return_value=types.Message(id=20, peer_id=CATEGORY_PEER, date=now, message="Original")
    )
    edit = mocker.patch.object(TelegramClient, "__call__", autospec=True)
    remove = mocker.patch.object(client, "delete_messages")
    message = types.Message(id=10, peer_id=SOURCE_PEER, date=now, message="Original")

    async def read_history():
        async with sessions() as session:
            result = await session.scalars(select(MessageHistory))
            return result.one()

    assert await receive(client, events.NewMessage, chat_id=SOURCE_ID, message=message)
    send.assert_awaited_once()
    assert send.call_args.kwargs["entity"] == CATEGORY_ID
    history = await read_history()
    assert (history.source_id, history.source_message_id) == (SOURCE_ID, 10)
    assert (history.category_id, history.category_message_id) == (CATEGORY_ID, 20)
    assert "Original" in history.data["first_message"]["source"]["text"]
    assert PENDING_PUBLICATION not in history.data
    status = await check_post_waiting_input(forwarded, menu)
    assert "https://t.me/c/2345678901/20" in status

    updated_at = now + timedelta(seconds=1)
    update = types.Message(id=10, peer_id=SOURCE_PEER, date=now, edit_date=updated_at, message="Updated")
    assert await receive(client, events.MessageEdited, chat_id=SOURCE_ID, message=update)
    request = edit.await_args.args[1]
    assert isinstance(request, EditMessageRequest)
    assert (request.peer, request.id) == (category_input, 20)
    assert "Updated" in request.message
    history = await read_history()
    assert history.edited_at == updated_at
    assert "Updated" in history.data["last_message_without_error"]["category"]["text"]

    assert await receive(client, events.MessageDeleted, chat_id=SOURCE_ID, deleted_ids=[10])
    remove.assert_awaited_once_with(entity=CATEGORY_ID, message_ids=20)
    history = await read_history()
    assert history.category_message_id is None
    assert history.deleted_at is not None
    assert history.data["last_message_without_error"]["source"] == {"id": 10, "chat_id": SOURCE_ID}

    assert "удалён в источнике" in await check_post_waiting_input(forwarded, menu)


async def test_filtered_and_unmonitored_posts_are_not_published(sessions, route, mocker):
    async with sessions() as session:
        rule = Filter(source_id=SOURCE_ID, pattern="blocked", type=FilterType.TEXT.value)
        session.add(rule)
        await session.commit()

    now = datetime.now(UTC)
    client = UserTelegramClient(None, 123, "test")
    _register_telethon_handlers(client)
    send = mocker.patch.object(client, "send_message")
    ack = mocker.patch.object(client, "send_read_acknowledge")
    filtered = types.Message(id=11, peer_id=SOURCE_PEER, date=now, message="blocked content")
    unmonitored = types.Message(id=21, peer_id=CATEGORY_PEER, date=now, message="unmonitored")
    assert await receive(client, events.NewMessage, chat_id=SOURCE_ID, message=filtered)
    assert not await receive(client, events.NewMessage, chat_id=CATEGORY_ID, message=unmonitored)
    send.assert_not_awaited()
    ack.assert_not_awaited()
    await queue.enqueue(SOURCE_ID, "ack", deleted_ids=[11])
    assert await worker.process_one(client)
    ack.assert_awaited_once_with(SOURCE_ID, max_id=11)
    async with sessions() as session:
        history = (await session.scalars(select(MessageHistory))).one()
        assert history.source_message_id == 11
        assert history.filter_id == rule.id
        assert history.category_message_id is None
        assert "exception" in history.data["first_message"]


async def test_durable_delivery_deduplicates_and_processes_a_full_message_lifecycle(sessions, route, mocker):

    from models import TelegramOutbox

    now = datetime.now(UTC)
    client = UserTelegramClient(None, 123, "test")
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
    from telethon.errors import FloodWaitError

    from models import TelegramOutbox

    now = datetime.now(UTC)
    client = UserTelegramClient(None, 123, "test")
    sent = types.Message(id=20, peer_id=CATEGORY_PEER, date=now, message="Original")

    async def send_message(**kwargs):
        return await client(SendMessageRequest(peer=types.InputPeerChannel(2345678901, 1), message=kwargs["message"]))

    mocker.patch.object(client, "send_message", side_effect=send_message)
    send = mocker.patch.object(TelegramClient, "__call__", side_effect=[FloodWaitError(request=None, capture=90), sent])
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


async def test_queued_album_caption_edit_waits_for_publication(sessions, route, mocker):
    from sqlalchemy import update

    from models import TelegramOutbox
    from plugins.user.sources_monitoring import new_message

    now = datetime.now(UTC).replace(microsecond=0)
    media = types.MessageMediaPhoto(photo=types.PhotoEmpty(123))
    first = types.Message(id=10, peer_id=SOURCE_PEER, date=now, message="Original caption", grouped_id=42, media=media)
    second = types.Message(id=11, peer_id=SOURCE_PEER, date=now, message="", grouped_id=42, media=media)
    revision = types.Message(
        id=10,
        peer_id=SOURCE_PEER,
        date=now,
        edit_date=now + timedelta(seconds=1),
        message="Edited caption",
        grouped_id=42,
        media=media,
    )
    destination = [
        types.Message(id=20 + index, peer_id=CATEGORY_PEER, date=now, message=post.message, grouped_id=84, media=media)
        for index, post in enumerate((first, second))
    ]
    send_album = mocker.patch.object(new_message, "send_album_with_entities", return_value=destination)
    edit_rpc = mocker.patch.object(TelegramClient, "__call__", autospec=True)
    client = UserTelegramClient(None, 123, "test")
    mocker.patch.object(client, "get_input_entity", return_value=types.InputPeerChannel(2345678901, 1))

    await queue.enqueue(SOURCE_ID, "edit", [revision])
    assert await worker.process_one(client)
    edit_rpc.assert_not_awaited()

    await queue.enqueue(SOURCE_ID, "new", [first])
    await queue.enqueue_unread_batch(SOURCE_ID, [first, second])
    await queue.release_unread_scan()
    async with sessions() as session:
        await session.execute(update(TelegramOutbox).where(TelegramOutbox.kind == "new").values(available_at=now))
        await session.commit()

    assert await worker.process_one(client)
    send_album.assert_awaited_once()
    assert [post.id for post in send_album.await_args.kwargs["messages"]] == [10, 11]
    edit_rpc.assert_not_awaited()

    async with sessions() as session:
        await session.execute(update(TelegramOutbox).where(TelegramOutbox.kind == "edit").values(available_at=now))
        await session.commit()

    assert await worker.process_one(client)
    request = edit_rpc.await_args.args[1]
    assert isinstance(request, EditMessageRequest)
    assert request.id == 20
    assert "Edited caption" in request.message
    async with sessions() as session:
        history = (await session.scalars(select(MessageHistory).order_by(MessageHistory.source_message_id))).all()
        assert [row.category_message_id for row in history] == [20, 21]
        assert history[0].edited_at == revision.edit_date


@pytest.mark.parametrize("legacy", [False, True])
async def test_repost_waits_for_original_reconciliation(sessions, route, mocker, legacy):
    from models import TelegramOutbox

    now = datetime.now(UTC).replace(microsecond=0)
    origin_peer = types.PeerChannel(1234567891)
    origin_id = SOURCE_ID - 1
    original = types.Message(id=10, peer_id=origin_peer, date=now, message="Original")
    async with sessions() as session:
        session.add(Source(id=origin_id, title="Other source", category_id=CATEGORY_ID))
        if legacy:
            session.add(
                MessageHistory(
                    source_id=origin_id,
                    source_message_id=10,
                    category_id=CATEGORY_ID,
                    created_at=now,
                    data={PENDING_PUBLICATION: True},
                )
            )
        await session.commit()

    if not legacy:
        await queue.enqueue(origin_id, "new", [original])
        claimed, _ = await worker._claim_command()
        await worker._set_command(claimed, "sending")
        await worker._recover_interrupted_commands()

    repost = types.Message(
        id=11,
        peer_id=SOURCE_PEER,
        date=now,
        message="Repost",
        fwd_from=types.MessageFwdHeader(date=now, from_id=origin_peer, channel_post=10),
    )
    await queue.enqueue(SOURCE_ID, "new", [repost])
    client = UserTelegramClient(None, 123, "test")
    send = mocker.patch.object(client, "send_message")
    assert await worker.process_one(client)
    send.assert_not_awaited()

    async with sessions() as session:
        event = await session.scalar(select(TelegramOutbox).where(TelegramOutbox.source_id == SOURCE_ID))
        assert event.status == "waiting_origin"
        assert await session.scalar(select(MessageHistory).where(MessageHistory.source_id == SOURCE_ID)) is None
        event.available_at = now
        if legacy:
            original_history = (await session.scalars(select(MessageHistory))).one()
            original_history.data = {}
        else:
            original_event = await session.get(TelegramOutbox, claimed.id)
            original_event.status = "done"
            original_event.finished_at = now
            original_history = MessageHistory(
                source_id=origin_id, source_message_id=10, category_id=CATEGORY_ID, created_at=now, data={}
            )
            session.add(original_history)
        original_history.category_message_id = 50
        await session.commit()
        original_history_id = original_history.id

    assert await worker.process_one(client)
    send.assert_not_awaited()
    async with sessions() as session:
        event = await session.scalar(select(TelegramOutbox).where(TelegramOutbox.source_id == SOURCE_ID))
        history = await session.scalar(select(MessageHistory).where(MessageHistory.source_id == SOURCE_ID))
        assert event.status == "done"
        assert history.repeat_history_id == original_history_id


async def test_outbox_owns_uncertainty_if_history_commit_fails_after_send(sessions, route, mocker):
    from models import TelegramOutbox
    from plugins.user.sources_monitoring import new_message

    now = datetime.now(UTC)
    client = UserTelegramClient(None, 123, "test")
    destination = types.InputPeerChannel(2345678901, 1)
    sent = types.Message(id=20, peer_id=CATEGORY_PEER, date=now, message="Original")
    transport = mocker.patch.object(TelegramClient, "__call__", return_value=sent)

    async def send_message(**kwargs):
        async with sessions() as session:
            assert (await session.scalars(select(MessageHistory))).all() == []
        return await client(SendMessageRequest(peer=destination, message=kwargs["message"]))

    mocker.patch.object(client, "send_message", side_effect=send_message)
    mocker.patch.object(new_message, "_save_history", side_effect=RuntimeError("history commit failed"))
    post = types.Message(id=10, peer_id=SOURCE_PEER, date=now, message="Original")
    await queue.enqueue(SOURCE_ID, "new", [post])
    assert await worker.process_one(client)
    await worker._recover_interrupted_commands()
    assert not await worker.process_one(client)
    transport.assert_awaited_once()
    async with sessions() as session:
        assert (await session.scalars(select(MessageHistory))).all() == []
        assert (await session.scalars(select(TelegramOutbox.status))).one() == "reconcile"

    forwarded = Message(
        message_id=1,
        date=now,
        chat=Chat(id=42, type="private"),
        forward_origin=MessageOriginChannel(date=now, chat=Chat(id=SOURCE_ID, type="channel"), message_id=10),
    )
    assert "требует сверки" in await check_post_waiting_input(forwarded, Menu("/o/:check_post/", user_id=42))


async def test_already_published_album_after_outbox_ttl_is_done_without_reconciliation(sessions, route, mocker):
    from sqlalchemy import update

    from models import TelegramOutbox

    now = datetime.now(UTC)
    posts = [
        types.Message(id=message_id, peer_id=SOURCE_PEER, date=now, message="Existing", grouped_id=123)
        for message_id in (10, 11)
    ]
    async with sessions() as session:
        session.add_all(
            MessageHistory(
                source_id=SOURCE_ID,
                source_message_id=post.id,
                source_media_group_id="123",
                category_id=CATEGORY_ID,
                category_message_id=post.id + 10,
                category_media_group_id="456",
                created_at=now - timedelta(days=10),
                data={},
            )
            for post in posts
        )
        await session.commit()

    await queue.enqueue_unread_batch(SOURCE_ID, posts)
    await queue.release_unread_scan()
    async with sessions() as session:
        await session.execute(update(TelegramOutbox).values(available_at=now))
        await session.commit()

    publish = mocker.patch.object(worker, "handle_new_messages")
    assert await worker.process_one(UserTelegramClient(None, 123, "test"))
    publish.assert_not_awaited()
    async with sessions() as session:
        events = (await session.scalars(select(TelegramOutbox))).all()
        assert len(events) == 2
        assert all(event.status == "done" and event.last_error is None for event in events)
        assert len((await session.scalars(select(MessageHistory))).all()) == 2


async def test_edit_refreshes_expired_replacement_media_without_changing_caption(sessions, route, mocker):
    from telethon.errors import FileReferenceExpiredError

    now = datetime.now(UTC).replace(microsecond=0)
    async with sessions() as session:
        session.add(
            MessageHistory(
                source_id=SOURCE_ID,
                source_message_id=10,
                category_id=CATEGORY_ID,
                category_message_id=20,
                category_message_rewritten=True,
                created_at=now,
                data={"first_message": {"category": {"text": "Old", "media": {"photo": {"id": 1}}}}},
            )
        )
        await session.commit()

    def photo_update(reference, caption):
        return types.Message(
            id=10,
            peer_id=SOURCE_PEER,
            date=now,
            edit_date=now,
            message=caption,
            media=types.MessageMediaPhoto(photo=types.Photo(2, 1, reference, now, [], 1)),
        )

    client = UserTelegramClient(None, 123, "test")
    mocker.patch.object(client, "get_input_entity", return_value=types.InputPeerChannel(2345678901, 1))
    fetch = mocker.patch.object(client, "get_messages", return_value=[photo_update(b"fresh", "Later edit")])
    requests = []

    async def call(request, **kwargs):
        requests.append(request)
        if len(requests) == 1:
            raise FileReferenceExpiredError(request=request)
        return "updates"

    mocker.patch.object(TelegramClient, "__call__", side_effect=call)
    await queue.enqueue(SOURCE_ID, "edit", [photo_update(b"expired", "Queued caption")])
    assert await worker.process_one(client)
    fetch.assert_awaited_once_with(SOURCE_ID, ids=[10])
    assert all(isinstance(request, EditMessageRequest) and request.id == 20 for request in requests)
    assert [request.media.id.file_reference for request in requests] == [b"expired", b"fresh"]
    assert all("Queued caption" in request.message and "Later edit" not in request.message for request in requests)
