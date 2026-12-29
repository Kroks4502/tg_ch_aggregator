"""PostgreSQL queue for Telegram events and their delivery state."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from telethon.types import MessageService

from db import AsyncSessionLocal
from models import TelegramOutbox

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


async def lock_source(session, source_id: int):
    await session.execute(text("SELECT pg_advisory_xact_lock(:source_id)"), {"source_id": source_id})


def pending_album(source_id, group_id):
    return (
        TelegramOutbox.source_id == source_id,
        TelegramOutbox.group_id == group_id,
        TelegramOutbox.kind == "new",
        TelegramOutbox.status == "pending",
    )


async def _enqueue_events(source_id, events) -> None:
    now = datetime.now(UTC)
    values = [
        {
            "source_id": source_id,
            "kind": kind,
            "message_id": message_id,
            "revision": revision,
            "payload": payload,
            "group_id": group_id,
            "available_at": now + ALBUM_WINDOW if group_id is not None else now,
        }
        for kind, message_id, revision, payload, group_id in events
    ]
    if not values:
        return

    async with AsyncSessionLocal() as session, session.begin():
        await lock_source(session, source_id)
        inserted_groups = await session.scalars(
            insert(TelegramOutbox)
            .values(values)
            .on_conflict_do_nothing(constraint="telegram_outbox_event_key")
            .returning(TelegramOutbox.group_id)
        )
        for group_id in set(inserted_groups) - {None}:
            conditions = pending_album(source_id, group_id)
            # A newly discovered member must inherit the group's existing retry delay.
            ready_at = select(func.max(TelegramOutbox.available_at)).where(*conditions).scalar_subquery()
            await session.execute(update(TelegramOutbox).where(*conditions).values(available_at=ready_at))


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
