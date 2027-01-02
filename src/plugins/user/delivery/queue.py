"""PostgreSQL queue for Telegram events and their delivery state."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from db import AsyncSessionLocal, get_engine
from models import TelegramOutbox
from plugins.user.utils.telethon_helpers import get_fwd_origin

ALBUM_WINDOW = timedelta(seconds=1)
DELIVERY_RETENTION = timedelta(days=7)
ORPHAN_EDIT_RETENTION = timedelta(days=1)
UNREAD_SCAN_LOCK = 905417553
READY_STATES = ("pending", "waiting_origin")
UNCLAIMED_STATES = ("staged", *READY_STATES)


async def enqueue(source_id: int, kind: str, messages=(), *, deleted_ids=()) -> None:
    if kind in {"delete", "ack"}:
        events = ((kind, message_id, "", None, None, None, (None, None)) for message_id in deleted_ids)
    else:
        events = (_message_event(kind, message) for message in messages)
    await _enqueue_events(source_id, events)


async def enqueue_unread_batch(source_id: int, messages: list) -> None:
    await _enqueue_events(source_id, (_message_event("new", message) for message in messages), staged=True)


async def enqueue_unread_ack(source_id: int, message_id: int) -> None:
    await _enqueue_events(source_id, [("ack", message_id, "", None, None, None, (None, None))], staged=True)


def _message_event(kind, message):
    payload = bytes(message)
    revision = sha256(payload).hexdigest() if kind == "edit" else ""
    group_id = getattr(message, "grouped_id", None) if kind == "new" else None
    origin = get_fwd_origin(message) if kind == "new" else None
    return kind, message.id, revision, payload, group_id, message.date, origin or (None, None)


async def lock_source(session, source_id: int):
    await session.execute(text("SELECT pg_advisory_xact_lock(:source_id)"), {"source_id": source_id})


def pending_album(source_id, group_id):
    return (
        TelegramOutbox.source_id == source_id,
        TelegramOutbox.group_id == group_id,
        TelegramOutbox.kind == "new",
        TelegramOutbox.status.in_(UNCLAIMED_STATES),
    )


async def _enqueue_events(source_id, events, *, staged=False) -> None:
    now = datetime.now(UTC)
    values = [
        {
            "source_id": source_id,
            "kind": kind,
            "message_id": message_id,
            "original_source_id": origin[0],
            "original_message_id": origin[1],
            "revision": revision,
            "payload": payload,
            "group_id": group_id,
            "status": "staged" if staged else "pending",
            "available_at": now + ALBUM_WINDOW if group_id is not None else now,
            "event_at": message_date if staged and message_date is not None else now,
        }
        for kind, message_id, revision, payload, group_id, message_date, origin in events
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
            first_event = select(func.min(TelegramOutbox.event_at)).where(*conditions).scalar_subquery()
            await session.execute(
                update(TelegramOutbox).where(*conditions).values(available_at=ready_at, event_at=first_event)
            )


@asynccontextmanager
async def unread_scan_lock():
    """Fence staging and release across startup, scheduled scans and replicas."""
    async with get_engine().connect() as connection:
        acquired = await connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": UNREAD_SCAN_LOCK})
        try:
            await connection.commit()
            yield acquired
        finally:
            if acquired:
                await connection.invalidate()


async def release_unread_scan():
    ready_at = datetime.now(UTC) + ALBUM_WINDOW
    async with AsyncSessionLocal() as session, session.begin():
        await session.execute(
            update(TelegramOutbox)
            .where(TelegramOutbox.status == "staged")
            .values(status="pending", available_at=func.greatest(TelegramOutbox.available_at, ready_at))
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
