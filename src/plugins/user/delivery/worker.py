"""Run the durable forwarding commands through a single Telegram sender."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select, text, tuple_, update
from sqlalchemy.orm import aliased
from telethon import errors
from telethon.extensions import BinaryReader

from clients import defer_telegram_flood_wait, delivery_mutation
from common.db_json_fields import PENDING_PUBLICATION
from db import AsyncSessionLocal, get_engine
from models import MessageHistory, Source, TelegramOutbox
from plugins.user.delivery.queue import (
    ORPHAN_EDIT_RETENTION,
    READY_STATES,
    UNCLAIMED_STATES,
    lock_source,
    pending_album,
)
from plugins.user.sources_monitoring.deleted_messages import delete_message
from plugins.user.sources_monitoring.edited_message import edited_message
from plugins.user.sources_monitoring.new_message import (
    PublicationDependencyPendingError,
    PublicationOutcomeUnknownError,
    handle_new_messages,
)
from plugins.user.utils.telethon_helpers import PublicationDeferred

logger = logging.getLogger(__name__)
SENDER_LOCK = 905417552
RETRY_DELAY = timedelta(seconds=30)


@dataclass(frozen=True)
class DeliveryBatch:
    id: int
    source_id: int
    kind: str
    created_at: datetime
    attempts: int
    event_ids: tuple[int, ...]


async def _set_command(command, status, *, error=None, delay=None):
    now = datetime.now(UTC)
    values = {"status": status, "last_error": error}
    if delay is not None:
        values["available_at"] = now + delay
    if status == "done":
        values["finished_at"] = now
    async with AsyncSessionLocal() as session, session.begin():
        result = await session.execute(
            update(TelegramOutbox)
            .where(
                TelegramOutbox.id.in_(command.event_ids),
                TelegramOutbox.attempts == command.attempts,
                TelegramOutbox.status.in_(("running", "sending")),
            )
            .values(**values)
        )
        if result.rowcount != len(command.event_ids):
            raise RuntimeError(f"Telegram command {command.id} is no longer owned by this sender")


class DeliveryAttempt:
    """Fence Telegram mutations and distinguish rejected requests from uncertain outcomes."""

    def __init__(self, command):
        self.command = command
        self.sending = False
        self.uncertain = False

    async def mutate(self, operation, *args, **kwargs):
        await _set_command(self.command, "sending")
        self.sending = True
        try:
            return await operation(*args, **kwargs)
        except errors.FloodWaitError as error:
            self.sending = False
            raise PublicationDeferred(error.seconds) from error
        except errors.MultiError as error:
            if all(isinstance(item, errors.FloodWaitError) for item in error.exceptions):
                self.sending = False
                raise PublicationDeferred(max(item.seconds for item in error.exceptions)) from error
            self.uncertain = True
            raise
        except (errors.BadRequestError, errors.FilerefUpgradeNeededError):
            self.sending = False
            raise
        except Exception:
            self.uncertain = True
            raise


async def _claim_command():
    now = datetime.now(UTC)
    earlier = aliased(TelegramOutbox)
    earlier_source = aliased(Source)
    category = (
        select(Source.category_id)
        .where(Source.id == TelegramOutbox.source_id)
        .correlate(TelegramOutbox)
        .scalar_subquery()
    )
    earlier_publication = (
        select(earlier.id)
        .join(earlier_source, earlier_source.id == earlier.source_id)
        .where(
            earlier_source.category_id == category,
            tuple_(earlier.event_at, earlier.id) < tuple_(TelegramOutbox.event_at, TelegramOutbox.id),
            earlier.kind == "new",
            earlier.status.in_(("pending", "running", "sending")),
        )
        .exists()
    )
    sibling = aliased(TelegramOutbox)
    album_not_ready = (
        select(sibling.id)
        .where(
            sibling.source_id == TelegramOutbox.source_id,
            sibling.group_id == TelegramOutbox.group_id,
            sibling.kind == "new",
            sibling.status.in_(UNCLAIMED_STATES),
            (sibling.status == "staged") | (sibling.available_at > now),
        )
        .exists()
    )
    async with AsyncSessionLocal() as session, session.begin():
        candidate = (
            await session.execute(
                select(TelegramOutbox.id, TelegramOutbox.source_id, TelegramOutbox.group_id)
                .where(
                    TelegramOutbox.status.in_(READY_STATES),
                    TelegramOutbox.available_at <= now,
                    (TelegramOutbox.kind != "new") | ~earlier_publication,
                    (TelegramOutbox.group_id.is_(None)) | ~album_not_ready,
                )
                .order_by(TelegramOutbox.event_at, TelegramOutbox.id)
                .limit(1)
            )
        ).one_or_none()
        if candidate is None:
            return None, []

        if candidate.group_id is not None:
            # Use the same lock order as ingestion. Recheck timing after waiting for a producer.
            await lock_source(session, candidate.source_id)
            conditions = pending_album(candidate.source_id, candidate.group_id)
        else:
            conditions = (TelegramOutbox.id == candidate.id, TelegramOutbox.status.in_(READY_STATES))
        events = (
            await session.scalars(
                select(TelegramOutbox).where(*conditions).order_by(TelegramOutbox.message_id).with_for_update()
            )
        ).all()
        now = datetime.now(UTC)
        if not events or any(event.status not in READY_STATES or event.available_at > now for event in events):
            return None, []

        attempts = max(event.attempts for event in events) + 1
        for event in events:
            event.status = "running"
            event.attempts = attempts
        command = DeliveryBatch(
            id=min(event.id for event in events),
            source_id=candidate.source_id,
            kind=events[0].kind,
            created_at=min(event.created_at for event in events),
            attempts=attempts,
            event_ids=tuple(event.id for event in events),
        )
        return command, events


async def _history(source_id, message_ids):
    async with AsyncSessionLocal() as session:
        return (
            await session.scalars(
                select(MessageHistory)
                .where(MessageHistory.source_id == source_id, MessageHistory.source_message_id.in_(message_ids))
                .order_by(MessageHistory.category_message_id.is_(None), MessageHistory.id.desc())
            )
        ).all()


def _restore_message(payload, client):
    with BinaryReader(payload) as reader:
        message = reader.tgread_object()
    message._finish_init(client, {}, None)
    return message


async def _ensure_album_can_be_published(source_id, group_id):
    async with AsyncSessionLocal() as session:
        finished_part = (
            select(TelegramOutbox.id)
            .where(
                TelegramOutbox.source_id == source_id,
                TelegramOutbox.group_id == group_id,
                TelegramOutbox.status.in_(("done", "reconcile")),
            )
            .exists()
        )
        recorded_publication = (
            select(MessageHistory.id)
            .where(
                MessageHistory.source_id == source_id,
                MessageHistory.source_media_group_id == str(group_id),
                or_(
                    MessageHistory.category_media_group_id.is_not(None),
                    MessageHistory.category_message_id.is_not(None),
                    MessageHistory.data[PENDING_PUBLICATION].as_boolean().is_(True),
                    MessageHistory.deleted_at.is_not(None),
                ),
            )
            .exists()
        )
        if await session.scalar(select(or_(finished_part, recorded_publication))):
            raise UncertainDeliveryError(f"Late parts for album {group_id}; earlier parts were already processed")


async def _dispatch(client, command, events):
    async with AsyncSessionLocal() as session:
        source = await session.get(Source, command.source_id)
    if source is None or source.is_deleted:
        return True

    kind = command.kind
    if kind == "ack":
        cutoff = events[0].message_id
        async with AsyncSessionLocal() as session:
            blocker = await session.scalar(
                select(TelegramOutbox.message_id)
                .where(
                    TelegramOutbox.source_id == command.source_id,
                    TelegramOutbox.message_id <= cutoff,
                    TelegramOutbox.kind == "new",
                    TelegramOutbox.status.in_(("staged", "pending", "running", "sending")),
                )
                .limit(1)
            )
        if blocker is not None:
            return False
        await client.send_read_acknowledge(command.source_id, max_id=cutoff)
        return True
    history = await _history(command.source_id, [event.message_id for event in events])
    if kind == "delete":
        if history:
            await delete_message(client, command.source_id, events[0].message_id)
        return True

    if kind == "edit":
        if not history:
            return datetime.now(UTC) - command.created_at >= ORPHAN_EDIT_RETENTION
        if history[0].data.get(PENDING_PUBLICATION) or (
            not history[0].category_message_id
            and not history[0].deleted_at
            and not history[0].data.get("first_message", {}).get("exception")
        ):
            return datetime.now(UTC) - command.created_at >= ORPHAN_EDIT_RETENTION
        message = _restore_message(events[0].payload, client)
        if history[0].edited_at is None or (
            message.edit_date is not None and message.edit_date >= history[0].edited_at
        ):
            await edited_message(client, message)
        return True

    if any(item.data.get(PENDING_PUBLICATION) for item in history):
        raise UncertainDeliveryError("Message history contains a pending publication")
    handled = {
        item.source_message_id
        for item in history
        if item.category_message_id is not None
        or item.deleted_at is not None
        or item.data.get("first_message", {}).get("exception")
    }
    remaining = [event for event in events if event.message_id not in handled]
    if not remaining:
        return True
    if events[0].group_id is not None:
        await _ensure_album_can_be_published(command.source_id, events[0].group_id)
    await _wait_for_uncertain_original(remaining)
    await handle_new_messages(client, [_restore_message(event.payload, client) for event in remaining])
    return True


async def _wait_for_uncertain_original(events):
    origins = {
        (event.original_source_id or event.source_id, event.original_message_id or event.message_id) for event in events
    }
    async with AsyncSessionLocal() as session:
        earlier = await session.scalar(
            select(TelegramOutbox.id)
            .where(
                TelegramOutbox.kind == "new",
                TelegramOutbox.status.in_(("sending", "reconcile")),
                or_(
                    tuple_(TelegramOutbox.source_id, TelegramOutbox.message_id).in_(origins),
                    and_(
                        TelegramOutbox.id < min(event.id for event in events),
                        tuple_(TelegramOutbox.original_source_id, TelegramOutbox.original_message_id).in_(origins),
                    ),
                ),
            )
            .limit(1)
        )
    if earlier is not None:
        raise PublicationDependencyPendingError(f"Publication {earlier} requires reconciliation")


class UncertainDeliveryError(RuntimeError):
    pass


async def process_one(client) -> bool:
    command, events = await _claim_command()
    if command is None:
        return False
    sender = DeliveryAttempt(command)
    mutation_token = delivery_mutation.set(sender.mutate)
    flood_token = defer_telegram_flood_wait.set(True)
    try:
        completed = await _dispatch(client, command, events)
        if sender.uncertain:
            raise UncertainDeliveryError("Telegram mutation outcome is unknown")
    except (PublicationDeferred, errors.FloodWaitError) as error:
        if sender.sending:
            await _set_command(command, "reconcile", error=str(error))
        else:
            await _set_command(command, "pending", error=str(error), delay=timedelta(seconds=max(1, error.seconds)))
    except PublicationDependencyPendingError as error:
        await _set_command(command, "waiting_origin", error=str(error), delay=RETRY_DELAY)
    except (UncertainDeliveryError, PublicationOutcomeUnknownError) as error:
        logger.warning("Telegram command %s requires reconciliation: %s", command.id, error)
        await _set_command(command, "reconcile", error=str(error))
    except Exception as error:
        logger.exception("Telegram command %s failed", command.id)
        status = "reconcile" if sender.sending or sender.uncertain or command.attempts >= 5 else "pending"
        await _set_command(command, status, error=str(error)[:500], delay=RETRY_DELAY)
    else:
        if completed:
            await _set_command(command, "done")
        else:
            await _set_command(command, "pending", delay=RETRY_DELAY)
    finally:
        defer_telegram_flood_wait.reset(flood_token)
        delivery_mutation.reset(mutation_token)
    return True


async def _recover_interrupted_commands():
    async with AsyncSessionLocal() as session, session.begin():
        await session.execute(update(TelegramOutbox).where(TelegramOutbox.status == "running").values(status="pending"))
        result = await session.execute(
            update(TelegramOutbox)
            .where(TelegramOutbox.status == "sending")
            .values(status="reconcile", last_error="Sender stopped before recording the Telegram outcome")
        )
        if result.rowcount:
            logger.warning("%s Telegram commands require reconciliation after restart", result.rowcount)


async def run_delivery_worker(client):
    # A session-level lock fences recovery and sending across overlapping processes.
    # The connection stays open for the lifetime of the sender.
    async with get_engine().connect() as connection:
        while not await connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": SENDER_LOCK}):
            await connection.rollback()
            await asyncio.sleep(1)
        try:
            backend_pid = await connection.scalar(text("SELECT pg_backend_pid()"))
            await connection.commit()
            await _recover_interrupted_commands()
            while True:
                if await connection.scalar(text("SELECT pg_backend_pid()")) != backend_pid:
                    raise RuntimeError("Telegram sender lost its PostgreSQL lock connection")
                await connection.commit()
                if not await process_one(client):
                    await asyncio.sleep(0.25)
        finally:
            await connection.invalidate()
