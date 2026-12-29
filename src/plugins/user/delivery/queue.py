"""PostgreSQL storage for Telegram source events and delivery commands."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from telethon.types import MessageService

from db import AsyncSessionLocal
from models import TelegramInbox, TelegramOutbox

ALBUM_WINDOW = timedelta(seconds=1)
DELIVERY_RETENTION = timedelta(days=7)
ORPHAN_EDIT_RETENTION = timedelta(days=1)


async def enqueue(source_id: int, kind: str, messages=(), *, deleted_ids=()) -> None:
    if kind in {"delete", "ack"}:
        events = ((kind, message_id, "", None, None) for message_id in deleted_ids)
    else:
        events = (_message_event(kind, message) for message in messages)
    await _enqueue_events(source_id, events)


async def enqueue_unread_batch(source_id: int, messages: list) -> None:
    events = (
        _message_event("service" if isinstance(message, MessageService) else "new", message) for message in messages
    )
    await _enqueue_events(source_id, events)


def _message_event(kind, message):
    payload = bytes(message)
    revision = sha256(payload).hexdigest() if kind == "edit" else ""
    group_id = getattr(message, "grouped_id", None) if kind == "new" else None
    return kind, message.id, revision, payload, group_id


async def _enqueue_events(source_id, events) -> None:
    now = datetime.now(UTC)
    async with AsyncSessionLocal() as session, session.begin():
        # Serialize ingest for a source across both producers and application instances.
        await session.execute(text("SELECT pg_advisory_xact_lock(:source_id)"), {"source_id": source_id})
        for kind, message_id, revision, payload, group_id in events:
            await _enqueue_event(session, source_id, kind, message_id, revision, payload, group_id, now)


async def _enqueue_event(session, source_id, kind, message_id, revision, payload, group_id, now):
    key = (source_id, message_id, kind, revision)
    if await session.get(TelegramInbox, key) is not None:
        return

    command = None
    if group_id is not None:
        command = await session.scalar(
            select(TelegramOutbox)
            .where(
                TelegramOutbox.source_id == source_id,
                TelegramOutbox.group_id == group_id,
                TelegramOutbox.kind == kind,
                TelegramOutbox.status == "pending",
            )
            .with_for_update()
        )
    if command is None:
        command = TelegramOutbox(source_id=source_id, kind=kind, group_id=group_id, available_at=now)
        session.add(command)
        await session.flush()
    if group_id is not None:
        command.available_at = max(command.available_at, now + ALBUM_WINDOW)

    await session.execute(
        insert(TelegramInbox).values(
            source_id=source_id,
            message_id=message_id,
            kind=kind,
            revision=revision,
            payload=payload,
            outbox_id=command.id,
        )
    )


async def cleanup_delivery_queue():
    now = datetime.now(UTC)
    async with AsyncSessionLocal() as session, session.begin():
        expired = (
            select(TelegramOutbox.id)
            .where(((TelegramOutbox.status == "done") & (TelegramOutbox.finished_at < now - DELIVERY_RETENTION)))
            .order_by(TelegramOutbox.finished_at)
            .limit(1000)
            .with_for_update(skip_locked=True)
        )
        await session.execute(delete(TelegramOutbox).where(TelegramOutbox.id.in_(expired)))
