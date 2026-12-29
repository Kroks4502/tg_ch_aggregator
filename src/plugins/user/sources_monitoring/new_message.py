import asyncio
import logging
from weakref import WeakValueDictionary

from sqlalchemy import and_, or_, select
from telethon import errors as telethon_errors
from telethon.types import MessageMediaPoll

from alerts.regex_rule import check_message_by_regex_alert_rule
from common.db_json_fields import DELIVERY_COMMAND_ID, PENDING_PUBLICATION
from common.notifier_registry import get_user_error_notifier
from db import AsyncSessionLocal
from models import MessageHistory, Source
from plugins.user.exceptions import (
    MessageBadRequestError,
    MessageBaseError,
    MessageBlockedByIdError,
    MessageBlockedByMediaGroupError,
    MessageCleanedFullyError,
    MessageFilteredError,
    MessageForwardsRestrictedError,
    MessageIdInvalidError,
    MessageRepeatedError,
    MessageTooLongError,
    MessageUnknownError,
)
from plugins.user.sources_monitoring.common import (
    add_header,
    album_publication_lock,
    cut_long_message,
    get_filter_id_or_none,
    get_reply_to,
    is_media_message_with_caption,
    is_monitored_filter,
    set_blocking,
)
from plugins.user.types import Operation
from plugins.user.utils.cleanup import cleanup_message
from plugins.user.utils.dump import dump_message
from plugins.user.utils.telethon_helpers import (
    PublicationDeferred,
    PublicationWaitInterrupted,
    copy_message,
    forward_messages,
    get_fwd_origin,
    msg_text,
    send_album_with_entities,
    tl_message_to_dict,
)

NEW = Operation.NEW

log = logging.getLogger(__name__)
_category_publication_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()
_albums_being_published: set[tuple[int, int]] = set()


# Alias для обратной совместимости с тестами и processing_unread_messages_job
async def new_message(client, message) -> None:
    """Wrapper: обработать одиночное сообщение (совместимость с тестами)."""
    await handle_new_messages(client, [message])


async def on_new_message(event, album_collector):
    """
    Telethon event handler для новых сообщений из источников.
    Регистрируется в main.py через client.add_event_handler.
    """
    if not await is_monitored_filter(event):
        return

    message = event.message
    client = event.client
    log.info("Live Telegram update: source=%s message=%s album=%s", message.chat_id, message.id, message.grouped_id)

    # Медиа-группы собираются буфером, одиночные — сразу
    if message.grouped_id is not None:
        await album_collector.add(
            chat_id=message.chat_id,
            grouped_id=message.grouped_id,
            message=message,
            callback=lambda msgs: handle_new_messages(client, msgs),
        )
    else:
        await handle_new_messages(client, [message])


async def handle_new_messages(client, source_messages: list) -> None:
    first_message = source_messages[0]
    if first_message.grouped_id is None:
        await _publish_new_messages(client, source_messages)
        return

    album_key = (first_message.chat_id, first_message.grouped_id)
    if album_key in _albums_being_published:
        return

    # Edits also use the lock, so a held lock alone does not identify a duplicate publication.
    _albums_being_published.add(album_key)
    try:
        async with album_publication_lock(first_message):
            await _publish_new_messages(client, source_messages)
    finally:
        _albums_being_published.remove(album_key)


async def _publish_new_messages(client, source_messages: list) -> None:  # noqa: C901
    """
    Основная логика обработки нового сообщения (одиночного или альбома).
    Вызывается и из event handler'а, и из processing_unread_messages_job.
    """
    first_msg = source_messages[0]
    is_album = len(source_messages) > 1

    log.debug(
        "Source %s posted message %s (album=%s)",
        first_msg.chat_id,
        first_msg.id,
        is_album,
    )
    for msg in source_messages:
        dump_message(message=msg, operation=NEW)

    blocked = None
    source = None
    history: dict[int, MessageHistory] = {}
    published = []
    exc = None
    reserved = False
    finished = False
    rate_limited = False
    try:
        blocked = set_blocking(
            operation=NEW,
            message=first_msg,
            block_value=first_msg.grouped_id or first_msg.id,
        )

        async with AsyncSessionLocal() as session:
            source = await session.get(Source, first_msg.chat_id)

        repeated = False
        filtered = False
        for msg in source_messages:
            repeat_history_id = await get_repeated_history_id_or_none(msg)
            filter_id = await get_filter_id_or_none(message=msg, source_id=source.id)
            repeated = repeated or bool(repeat_history_id)
            filtered = filtered or bool(filter_id)

            fwd_origin = get_fwd_origin(msg)
            history[msg.id] = MessageHistory(
                source_id=source.id,
                source_message_id=msg.id,
                source_media_group_id=str(msg.grouped_id) if msg.grouped_id is not None else None,
                source_forward_from_chat_id=fwd_origin[0] if fwd_origin else None,
                source_forward_from_message_id=fwd_origin[1] if fwd_origin else None,
                category_id=source.category_id,
                repeat_history_id=repeat_history_id,
                filter_id=filter_id,
                created_at=msg.date,
                data=dict(first_message=dict(source=tl_message_to_dict(msg))),
            )

        if repeated:
            raise MessageRepeatedError(operation=NEW, message=first_msg)

        if filtered:
            raise MessageFilteredError(operation=NEW, message=first_msg)

        for history_obj in history.values():
            history_obj.data = {**history_obj.data, PENDING_PUBLICATION: True}
            if isinstance(command_id := getattr(client, "delivery_command_id", None), int):
                history_obj.data[DELIVERY_COMMAND_ID] = command_id
        try:
            await _save_history(history.values())
        except BaseException:
            # A lost commit response may have left the reservation in PostgreSQL.
            history.clear()
            raise
        reserved = True

        # Concurrent Telegram sends can interleave the message IDs of separate albums.
        async with _category_publication_locks.setdefault(source.category_id, asyncio.Lock()):
            if not is_album:
                category_messages = [await new_one_message(client, first_msg, source)]
                log.info(
                    "Source %s message %s published to category %s",
                    first_msg.chat_id,
                    first_msg.id,
                    source.category_id,
                )
            else:
                category_messages = await new_media_group_messages(client, source_messages, source)
                log.info(
                    "Source %s album %s published to category %s (%d messages)",
                    first_msg.chat_id,
                    first_msg.grouped_id,
                    source.category_id,
                    len(source_messages),
                )

        for src_msg, cat_msg in zip(source_messages, category_messages):
            if cat_msg is None:
                continue
            history_obj = history[src_msg.id]
            history_obj.category_message_rewritten = _should_rewrite(src_msg, source)
            history_obj.category_message_id = cat_msg.id
            history_obj.category_media_group_id = str(cat_msg.grouped_id) if cat_msg.grouped_id is not None else None
            history_obj.data = {
                **history_obj.data,
                "first_message": {**history_obj.data["first_message"], "category": tl_message_to_dict(cat_msg)},
            }

            published.append(cat_msg)

        finished = len(published) == len(source_messages)
    except _PublicationPendingError:
        history.clear()
        log.warning("Publication needs reconciliation for source %s message %s", first_msg.chat_id, first_msg.id)
        return
    except (MessageBlockedByIdError, MessageBlockedByMediaGroupError):
        return
    except PublicationDeferred:
        # The worker removes the reservation in the transaction that schedules the retry.
        history.clear()
        rate_limited = True
        raise
    except PublicationWaitInterrupted:
        rate_limited = True
        raise
    except telethon_errors.FloodWaitError as error:
        rate_limited = True
        log.warning("Telegram rate limited source %s message %s: %s", first_msg.chat_id, first_msg.id, error)
    except MessageBaseError as e:
        exc = e
    except telethon_errors.MessageIdInvalidError as error:
        exc = MessageIdInvalidError(operation=NEW, message=first_msg, error=error)
    except telethon_errors.ChatForwardsRestrictedError:
        exc = MessageForwardsRestrictedError(operation=NEW, message=first_msg)
        if source and not source.is_rewrite:
            await get_user_error_notifier().report(
                f"⚠ Источник {source.title or first_msg.chat_id} запрещает пересылку. "
                "Установите режим перепечатывания сообщений."
            )
    except telethon_errors.MessageTooLongError as error:
        exc = MessageTooLongError(operation=NEW, message=first_msg, error=error)
    except telethon_errors.BadRequestError as error:
        exc = MessageBadRequestError(operation=NEW, message=first_msg, error=error)
    except Exception as error:
        if not history:
            raise
        exc = MessageUnknownError(operation=NEW, message=first_msg, error=error)
    finally:
        known_failure = exc is not None and not isinstance(exc, MessageUnknownError)
        for history_obj in history.values():
            data = history_obj.data.copy()
            if history_obj.category_message_id is not None or known_failure or rate_limited:
                data.pop(PENDING_PUBLICATION, None)
            if exc:
                data["first_message"] = {**data["first_message"], "exception": exc.to_dict()}
            history_obj.data = data

        try:
            if history:
                await _save_history(history.values())
        except Exception:
            log.exception("Could not finalize publication history for %s/%s", first_msg.chat_id, first_msg.id)
            raise
        finally:
            if blocked is not None:
                blocked.remove(value=first_msg.grouped_id or first_msg.id)

        if reserved and not (finished or known_failure or rate_limited):
            log.error("Publication needs reconciliation for source %s message %s", first_msg.chat_id, first_msg.id)

        if finished or known_failure:
            try:
                await client.send_read_acknowledge(
                    first_msg.chat_id,
                    max_id=max(m.id for m in source_messages),
                )
            except Exception:
                log.exception("Could not acknowledge source %s message %s", first_msg.chat_id, first_msg.id)

    for message in published:
        try:
            await check_message_by_regex_alert_rule(category_id=source.category_id, message=tl_message_to_dict(message))
        except Exception:
            log.exception("Could not evaluate regex alerts for message %s", message.id)


class _PublicationPendingError(Exception):
    pass


async def _save_history(items):
    async with AsyncSessionLocal() as session:
        for item in items:
            session.add(item)
        await session.commit()


async def get_repeated_history_id_or_none(message) -> int | None:
    """Проверить, пересылалось ли сообщение раньше (дедупликация)."""
    fwd_origin = get_fwd_origin(message)
    if fwd_origin:
        source_chat_id, source_message_id = fwd_origin
    else:
        source_chat_id = message.chat_id
        source_message_id = message.id

    pending = MessageHistory.data[PENDING_PUBLICATION].as_boolean().is_(True)
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(MessageHistory.id, pending)
            .where(
                or_(
                    and_(
                        MessageHistory.source_id == source_chat_id,
                        MessageHistory.source_message_id == source_message_id,
                    ),
                    and_(
                        MessageHistory.source_id == message.chat_id,
                        MessageHistory.source_message_id == message.id,
                    ),
                    and_(
                        MessageHistory.source_forward_from_chat_id == source_chat_id,
                        MessageHistory.source_forward_from_message_id == source_message_id,
                    ),
                ),
                or_(MessageHistory.category_message_id.isnot(None), pending),
            )
            .order_by(pending.desc())
            .limit(1)
        )
        row = result.one_or_none()

    if row is None:
        return None
    history_id, publication_pending = row
    if publication_pending:
        raise _PublicationPendingError
    return history_id


def _should_rewrite(message, source: Source) -> bool:
    # Forward the native poll because Telegram polls cannot carry the rewrite header.
    return False if isinstance(message.media, MessageMediaPoll) else source.is_rewrite


async def new_one_message(client, message, source: Source, disable_notification: bool = False):
    """
    Переслать или перепечатать одиночное сообщение в категорию.
    """
    if not _should_rewrite(message, source):
        result = await forward_messages(
            client,
            target_chat_id=source.category_id,
            source_chat_id=message.chat_id,
            message_ids=[message.id],
            disable_notification=disable_notification,
        )
        return result[0] if isinstance(result, list) else result

    is_media = is_media_message_with_caption(operation=NEW, message=message)

    await cleanup_message(message=message, source=source)

    if not (msg_text(message) or is_media):
        raise MessageCleanedFullyError(operation=NEW, message=message)

    await add_header(client, source=source, message=message)
    cut_long_message(message=message)

    reply_to = await get_reply_to(client, message, source.category_id)

    return await copy_message(
        client,
        target_chat_id=source.category_id,
        message=message,
        reply_to=reply_to,
        disable_notification=disable_notification,
    )


async def new_media_group_messages(
    client,
    messages: list,
    source: Source,
    disable_notification: bool = False,
) -> list:
    """
    Переслать или перепечатать медиа-группу в категорию.
    """
    if not source.is_rewrite:
        return await forward_messages(
            client,
            target_chat_id=source.category_id,
            source_chat_id=messages[0].chat_id,
            message_ids=[m.id for m in messages],
            disable_notification=disable_notification,
        )

    media_has_caption = False
    for msg in messages:
        if msg_text(msg):
            media_has_caption = True
            await cleanup_message(message=msg, source=source)
            await add_header(client, source=source, message=msg)
            cut_long_message(message=msg)

    if not media_has_caption:
        await add_header(client, source=source, message=messages[0])

    return await send_album_with_entities(
        client,
        target_chat_id=source.category_id,
        messages=messages,
        disable_notification=disable_notification,
    )
