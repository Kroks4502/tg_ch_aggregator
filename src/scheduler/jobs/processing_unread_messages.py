import asyncio
import logging
from random import uniform

from sqlalchemy import select
from telethon.errors import ServerError, TimedOutError
from telethon.tl.functions.messages import GetDialogsRequest
from telethon.types import MessageService

from db import AsyncSessionLocal
from models import Source
from plugins.user.delivery.queue import enqueue_unread_ack, enqueue_unread_batch, release_unread_scan, unread_scan_lock

logger = logging.getLogger(__name__)
UNREAD_BATCH_SIZE = 100


async def processing_unread_messages_job(telethon_user_client):
    async with unread_scan_lock() as acquired:
        if acquired:
            await _scan_with_retry(telethon_user_client)
            await release_unread_scan()


async def _scan_with_retry(telethon_user_client):
    try:
        await _scan_unread_dialogs(telethon_user_client)
    except (ServerError, TimedOutError) as error:
        if not isinstance(error.request, GetDialogsRequest):
            raise
        delay = uniform(30, 60)
        logger.warning("Telegram dialog listing failed. Retrying unread scan in %.1fs: %s", delay, error)
        await asyncio.sleep(delay)
        await _scan_unread_dialogs(telethon_user_client)


async def _scan_unread_dialogs(telethon_user_client):
    async with AsyncSessionLocal() as session:
        rows = await session.scalars(select(Source.id).where(Source.is_deleted.is_(False)))
        sources_ids: set[int] = set(rows.all())

    async for dialog in telethon_user_client.iter_dialogs():
        if dialog.unread_count and dialog.id in sources_ids:
            await _enqueue_unread_dialog(telethon_user_client, dialog)


async def _enqueue_unread_dialog(client, dialog):
    batch = []
    max_id = None
    async for group in _iter_unread_groups(client, dialog):
        max_id = group[-1].id
        if isinstance(group[0], MessageService):
            continue
        if batch and len(batch) + len(group) > UNREAD_BATCH_SIZE:
            await enqueue_unread_batch(dialog.id, batch)
            batch = []
        batch.extend(group)

    if batch:
        await enqueue_unread_batch(dialog.id, batch)
    if max_id is not None:
        await enqueue_unread_ack(dialog.id, max_id)
        logger.debug("Queued unread messages for source %s through message %s", dialog.id, max_id)


async def _iter_unread_groups(client, dialog):
    group = []
    group_id = None
    first = True
    # Freeze the unread range and read oldest first so newly arriving messages
    # cannot extend this scan or move its acknowledgement watermark.
    async for message in client.iter_messages(
        dialog.id,
        min_id=dialog.dialog.read_inbox_max_id,
        max_id=dialog.dialog.top_message + 1,
        reverse=True,
    ):
        message_group = getattr(message, "grouped_id", None)
        if group and (message_group is None or message_group != group_id):
            yield group
            group = []

        if first and message_group is not None:
            # The read cursor can cut through the first album.
            async for earlier in client.iter_messages(dialog.id, max_id=message.id, limit=9):
                if getattr(earlier, "grouped_id", None) != message_group:
                    break
                group.append(earlier)
            group.reverse()

        group.append(message)
        group_id = message_group
        first = False

    if group:
        yield group
