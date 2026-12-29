import asyncio
import logging

from sqlalchemy import select, text
from telethon import errors as telethon_errors

from db import AsyncSessionLocal
from models import MessageHistory, Source
from plugins.user.exceptions import (
    MessageBadRequestError,
    MessageBaseError,
    MessageFilteredError,
    MessageIdInvalidError,
    MessageNotFoundOnHistoryError,
    MessageNotModifiedError,
    MessageNotOnCategoryError,
    MessageNotRewrittenError,
    MessageTooLongError,
    MessageUnknownError,
)
from plugins.user.sources_monitoring.common import (
    add_header,
    album_publication_lock,
    cut_long_message,
    get_filter_id_or_none,
    get_input_media_for_album,
    is_monitored_filter,
    set_blocking,
)
from plugins.user.types import Operation
from plugins.user.utils.cleanup import cleanup_message
from plugins.user.utils.dump import dump_message
from plugins.user.utils.telethon_helpers import (
    edit_message_with_entities,
    msg_entities,
    msg_has_media,
    msg_text,
    tl_message_to_dict,
)

EDIT = Operation.EDIT

log = logging.getLogger(__name__)


# Alias для обратной совместимости с тестами
async def edited_message(client, message) -> None:
    """Wrapper: обработать изменённое сообщение (совместимость с тестами)."""
    await _handle_edited_message(client, message)


async def on_edited_message(event, album_collector):
    """
    Telethon event handler для изменённых сообщений из источников.
    Регистрируется в main.py через client.add_event_handler.
    """
    if not await is_monitored_filter(event):
        return

    message = event.message
    if message.grouped_id is None:
        await _handle_edited_message(event.client, message)
        return

    await album_collector.wait_for_dispatch(message.chat_id, message.grouped_id)
    async with album_publication_lock(message):
        await _handle_edited_message(event.client, message)


async def _handle_edited_message(client, message) -> None:  # noqa: C901
    """Основная логика обработки изменённого сообщения."""
    log.debug("Source %s edited message %s", message.chat_id, message.id)
    dump_message(message=message, operation=EDIT)

    blocked = None
    history_obj = None
    history_data = {}
    exc = None

    async with AsyncSessionLocal() as session:
        try:
            blocked = set_blocking(
                operation=EDIT,
                message=message,
                block_value=message.id,
            )

            history_obj = await session.scalar(
                select(MessageHistory)
                .where(
                    MessageHistory.source_id == message.chat_id,
                    MessageHistory.source_message_id == message.id,
                )
                .order_by(MessageHistory.category_message_id.is_(None), MessageHistory.id.desc())
            )

            if not history_obj:
                raise MessageNotFoundOnHistoryError(operation=EDIT, message=message)

            history_obj.edited_at = message.edit_date
            history_data["source"] = tl_message_to_dict(message)

            if not history_obj.category_message_id:
                raise MessageNotOnCategoryError(operation=EDIT, message=message)

            if not history_obj.category_message_rewritten:
                raise MessageNotRewrittenError(operation=EDIT, message=message)

            source = await session.get(Source, message.chat_id)

            filter_id = await get_filter_id_or_none(message=message, source_id=source.id)
            history_obj.filter_id = filter_id
            if filter_id:
                raise MessageFilteredError(operation=EDIT, message=message)

            is_media = msg_has_media(message)

            if msg_text(message):
                await cleanup_message(message=message, source=source)
                await add_header(client, source=source, message=message)
                cut_long_message(message=message)
            elif not history_obj.category_media_group_id or not await _is_text_in_mediagroup(history_obj):
                await add_header(client, source=source, message=message)

            edited = tl_message_to_dict(message)
            published = (
                history_obj.data.get("last_message_without_error", {}).get("category")
                or history_obj.data.get("first_message", {}).get("category")
                or {}
            )
            edited_media = _media_identity(edited)
            if edited_media is not None and _media_identity(published) is None:
                current = await client.get_messages(history_obj.category_id, ids=history_obj.category_message_id)
                if current is not None:
                    published = tl_message_to_dict(current)

            replace_media = is_media and (edited_media is None or edited_media != _media_identity(published))
            text = msg_text(message) or ""
            if (
                replace_media
                or not published
                or text != (published.get("text") or published.get("caption") or "")
                or (edited.get("entities") or [])
                != (published.get("entities") or published.get("caption_entities") or [])
            ):
                await edit_message_with_entities(
                    client,
                    chat_id=history_obj.category_id,
                    msg_id=history_obj.category_message_id,
                    text=text,
                    entities=msg_entities(message) or [],
                    media=get_input_media_for_album(message) if replace_media else None,
                )
                log.info(
                    "Source %s message %s updated in category %s",
                    message.chat_id,
                    message.id,
                    history_obj.category_id,
                )

            history_data["category"] = {
                **edited,
                "id": history_obj.category_message_id,
                "chat_id": history_obj.category_id,
                "grouped_id": history_obj.category_media_group_id,
                "text": text or None,
                "media": edited.get("media") if replace_media else published.get("media"),
            }

        except asyncio.CancelledError:
            history_obj = None
            raise
        except MessageBaseError as e:
            exc = e
        except telethon_errors.MessageNotModifiedError as error:
            exc = MessageNotModifiedError(operation=EDIT, message=message, error=error)
        except telethon_errors.MessageIdInvalidError as error:
            exc = MessageIdInvalidError(operation=EDIT, message=message, error=error)
        except telethon_errors.MessageTooLongError as error:
            exc = MessageTooLongError(operation=EDIT, message=message, error=error)
        except telethon_errors.BadRequestError as error:
            exc = MessageBadRequestError(operation=EDIT, message=message, error=error)
        except Exception as error:
            exc = MessageUnknownError(operation=EDIT, message=message, error=error)
        finally:
            if blocked:
                blocked.remove(value=message.id)

            if history_obj:
                if exc:
                    history_data["exception"] = exc.to_dict()
                    history_obj.data = {**history_obj.data, "last_message_with_error": history_data}
                else:
                    history_obj.data = {**history_obj.data, "last_message_without_error": history_data}

                session.add(history_obj)
                await session.commit()


def _media_identity(snapshot: dict) -> tuple | None:
    media = snapshot.get("media") or {}
    for kind in ("photo", "document"):
        item = media.get(kind) or {}
        if item.get("id") is not None:
            return kind, str(item["id"]), bool(media.get("spoiler"))
    return None


async def _is_text_in_mediagroup(history_obj: MessageHistory) -> bool:
    """Есть ли текст хотя бы в одном сообщении медиа-группы (кроме текущего)."""
    sql = text("""
        SELECT 1 FROM message_history
        WHERE category_id = :category_id
          AND category_media_group_id = :media_group_id
          AND category_message_id != :msg_id
          AND (
            (data->'last_message_without_error'->'category'->>'text' IS NOT NULL)
            OR (
              data->'last_message_without_error'->'category' IS NULL
              AND COALESCE(
                data->'first_message'->'category'->>'text',
                data->'first_message'->'category'->>'caption'
              ) IS NOT NULL
            )
          )
        LIMIT 1
    """)
    async with AsyncSessionLocal() as session:
        result = await session.scalar(
            sql,
            {
                "category_id": history_obj.category_id,
                "media_group_id": history_obj.category_media_group_id,
                "msg_id": history_obj.category_message_id,
            },
        )
    return result is not None
