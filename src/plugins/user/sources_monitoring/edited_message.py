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
    msg_text,
    tl_message_to_dict,
)

EDIT = Operation.EDIT

log = logging.getLogger(__name__)


# Alias для обратной совместимости с тестами
async def edited_message(client, message) -> None:
    """Wrapper: обработать изменённое сообщение (совместимость с тестами)."""
    await _handle_edited_message(client, message)


async def on_edited_message(event):
    """
    Telethon event handler для изменённых сообщений из источников.
    Регистрируется в main.py через client.add_event_handler.
    """
    if not await is_monitored_filter(event):
        return

    message = event.message
    client = event.client
    await _handle_edited_message(client, message)


async def _handle_edited_message(client, message) -> None:  # noqa: C901
    """Основная логика обработки изменённого сообщения."""
    log.debug("Источник %s изменил сообщение %s", message.chat_id, message.id)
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
                select(MessageHistory).where(
                    MessageHistory.source_id == message.chat_id,
                    MessageHistory.source_message_id == message.id,
                )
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

            is_media = message.media is not None

            if msg_text(message):
                await cleanup_message(message=message, source=source)
                await add_header(client, source=source, message=message)
                cut_long_message(message=message)
            elif not history_obj.category_media_group_id or not await _is_text_in_mediagroup(history_obj):
                await add_header(client, source=source, message=message)

            if is_media:
                await edit_message_with_entities(
                    client,
                    chat_id=history_obj.category_id,
                    msg_id=history_obj.category_message_id,
                    text=msg_text(message) or "",
                    entities=msg_entities(message) or [],
                    media=get_input_media_for_album(message),
                )
                # Получаем обновлённое сообщение для сохранения в history
                try:
                    cat_messages = await client.get_messages(
                        history_obj.category_id,
                        ids=[history_obj.category_message_id],
                    )
                    category_message = cat_messages[0] if cat_messages else None
                except Exception:
                    category_message = None
            else:
                # Редактируем текстовое сообщение через edit_message_with_entities
                await edit_message_with_entities(
                    client,
                    chat_id=history_obj.category_id,
                    msg_id=history_obj.category_message_id,
                    text=msg_text(message) or "",
                    entities=msg_entities(message) or [],
                )
                category_message = None

            log.info(
                "Источник %s изменил сообщение %s → обновлено в категории %s",
                message.chat_id,
                message.id,
                source.category_id,
            )

            if category_message:
                history_data["category"] = tl_message_to_dict(category_message)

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
                    history_obj.data["last_message_with_error"] = history_data
                else:
                    history_obj.data["last_message_without_error"] = history_data

                session.add(history_obj)
                await session.commit()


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
              AND data->'first_message'->'category'->>'text' IS NOT NULL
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
