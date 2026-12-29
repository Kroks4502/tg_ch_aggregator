import asyncio
import logging
from random import uniform

from sqlalchemy import select
from telethon.errors import ServerError, TimedOutError
from telethon.tl.functions.messages import GetDialogsRequest
from telethon.types import MessageService

from db import AsyncSessionLocal
from models import Source
from plugins.user.sources_monitoring.new_message import handle_new_messages
from plugins.user.sources_monitoring.service_message import on_service_message

logger = logging.getLogger(__name__)


async def processing_unread_messages_job(telethon_user_client):
    """Обработка непрочитанных сообщений UserBot."""
    logger.debug("Starting job...")
    try:
        groups = await _get_unread_message_groups(telethon_user_client)
    except (ServerError, TimedOutError) as error:
        if not isinstance(error.request, GetDialogsRequest):
            raise
        delay = uniform(30, 60)
        logger.warning("Telegram dialog listing failed. Retrying unread scan in %.1fs: %s", delay, error)
        await asyncio.sleep(delay)
        groups = await _get_unread_message_groups(telethon_user_client)
    logger.info("Found %d message groups (singles + albums)", len(groups))
    for messages in groups:
        first = messages[0]
        if isinstance(first, MessageService):
            await on_service_message(telethon_user_client, first)
        else:
            logger.info(
                "Unread Telegram scan: source=%s messages=%s", first.chat_id, [message.id for message in messages]
            )
            await handle_new_messages(telethon_user_client, messages)
    logger.debug("Job completed")


async def _get_unread_message_groups(telethon_user_client) -> list[list]:
    """
    Получить непрочитанные сообщения из источников, сгруппированные по альбомам.

    Возвращает список групп, каждая группа = [message] для одиночного
    или [msg1, msg2, ...] для альбома, отсортированный по дате первого сообщения.
    """
    logger.debug("Getting unread messages...")

    async with AsyncSessionLocal() as session:
        rows = await session.scalars(select(Source.id).where(Source.is_deleted.is_(False)))
        sources_ids: set[int] = set(rows.all())

    albums: dict[tuple[int, int], list] = {}
    singles: list[list] = []

    async for dialog in telethon_user_client.iter_dialogs():
        if dialog.unread_count == 0 or dialog.id not in sources_ids:
            continue
        logger.debug("Dialog %s has %d unread messages", dialog.id, dialog.unread_count)

        oldest = None
        async for msg in telethon_user_client.iter_messages(dialog.id, limit=dialog.unread_count):
            oldest = msg
            if not getattr(msg, "grouped_id", None):
                singles.append([msg])
            else:
                albums.setdefault((msg.chat_id, msg.grouped_id), []).append(msg)

        # Окно непрочитанных может начинаться в середине альбома.
        if oldest and getattr(oldest, "grouped_id", None):
            album = albums[(oldest.chat_id, oldest.grouped_id)]
            async for msg in telethon_user_client.iter_messages(dialog.id, max_id=oldest.id, limit=9):
                if getattr(msg, "grouped_id", None) != oldest.grouped_id:
                    break
                album.append(msg)

    album_groups = [sorted(msgs, key=lambda m: m.id) for msgs in albums.values()]
    all_groups = singles + album_groups
    return sorted(all_groups, key=lambda msgs: msgs[0].date)
