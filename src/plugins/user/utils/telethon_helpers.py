"""
Утилиты для работы с Telethon-клиентом userbot'а.

Весь Telethon-специфичный код — маппинг атрибутов сообщений, отправка медиа-групп
с сохранением entities, копирование сообщений — сосредоточен здесь, чтобы
хендлеры и утилиты (cleanup, rewriter) не зависели напрямую от Telethon API.
"""

import asyncio
import json
import logging
import random as _random
import re
from functools import partial

from telethon import errors as _tl_errors
from telethon import utils as _tl_utils
from telethon.tl import types as _tl_types
from telethon.tl.functions.messages import (
    EditMessageRequest as _EditMessageRequest,
)
from telethon.tl.functions.messages import (
    SendMediaRequest,
    SendMessageRequest,
)
from telethon.tl.functions.messages import (
    SendMultiMediaRequest as _SendMultiMediaRequest,
)
from telethon.tl.types import InputSingleMedia as _InputSingleMedia

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Работа с атрибутами сообщений
# ---------------------------------------------------------------------------


def msg_text(message) -> str | None:
    """
    Текст сообщения или подпись медиа.

    В Telethon и текст, и подпись хранятся в одном поле message.message
    Поле message.text содержит кешированное форматированное представление.
    """
    return message.message or None


def msg_entities(message) -> list | None:
    """
    Entities форматирования (для текста и для подписи медиа).

    В Telethon хранятся в message.entities независимо от типа сообщения.
    """
    return message.entities or None


def msg_has_media(message) -> bool:
    """
    True, если сообщение содержит медиа помимо предпросмотра ссылки.
    """
    return message.media is not None and not isinstance(
        message.media, (_tl_types.MessageMediaWebPage, _tl_types.MessageMediaEmpty)
    )


def set_msg_text(message, text: str | None, entities: list | None) -> None:
    """
    Установить текст/подпись и entities сообщения (мутирует объект).

    Telethon сообщения — обычные Python-объекты; поле message.message
    доступно для записи напрямую.

    :param message: Объект сообщения Telethon.
    :param text: Новый текст/подпись. None или пустая строка → "".
    :param entities: Новый список entities. None → [].
    """
    message.message = text or ""
    message.entities = entities or []


# ---------------------------------------------------------------------------
# Ссылки и идентификаторы
# ---------------------------------------------------------------------------


def get_message_link(chat_id: int, msg_id: int) -> str:
    """
    Ссылка на сообщение в закрытом канале/супергруппе.

    Для chat_id вида -100XXXXXXXXXX берём XXXXXXXXXX (bare channel id).
    """
    bare_id = abs(chat_id) - 10**12
    return f"https://t.me/c/{bare_id}/{msg_id}"


def get_fwd_origin(message) -> tuple[int, int] | None:
    """
    Определить оригинальный источник пересланного сообщения.

    :return: (fwd_chat_id, fwd_msg_id) в формате -100XXXXXXXXXX или None,
             если сообщение не переслано из канала.
    """
    if not message.fwd_from:
        return None

    from_id = message.fwd_from.from_id
    channel_post = message.fwd_from.channel_post

    # Нас интересует только пересылка из канала с конкретным message_id
    if from_id is None or channel_post is None:
        return None

    try:
        fwd_chat_id = _tl_utils.get_peer_id(from_id)
    except Exception:
        log.debug("get_fwd_origin: could not get peer_id from %s", from_id)
        return None

    return fwd_chat_id, channel_post


def get_fwd_from_name(message) -> str | None:
    """
    Имя отправителя при пересылке.

    Используется, когда пользователь скрыл свой ID в настройках приватности.
    """
    if not message.fwd_from:
        return None
    return message.fwd_from.from_name or None


# ---------------------------------------------------------------------------
# Копирование и пересылка
# ---------------------------------------------------------------------------


class PublicationDeferred(asyncio.CancelledError):
    """A durable sender will retry after Telegram explicitly rejected the request."""

    def __init__(self, seconds: int):
        self.seconds = max(1, seconds)
        super().__init__(f"Telegram requested a {self.seconds}s wait")


def is_expired_file_reference(error) -> bool:
    return isinstance(error, (_tl_errors.FileReferenceExpiredError, _tl_errors.FilerefUpgradeNeededError)) or (
        isinstance(error, _tl_errors.BadRequestError)
        and re.fullmatch(r"FILE_REFERENCE(?:_\d+)?_EXPIRED", error.message or "") is not None
    )


def _reference_media(message):
    if isinstance(message.media, _tl_types.MessageMediaPhoto):
        return message.media.photo
    if isinstance(message.media, _tl_types.MessageMediaDocument):
        return message.media.document
    return None


async def retry_with_fresh_media(client, messages, operation):
    try:
        return await operation()
    except (_tl_errors.BadRequestError, _tl_errors.FilerefUpgradeNeededError) as error:
        if not is_expired_file_reference(error):
            raise

        references = {
            message.id: item
            for message in messages
            if isinstance(item := _reference_media(message), (_tl_types.Photo, _tl_types.Document))
        }
        if not references:
            raise
        refreshed = await client.get_messages(messages[0].chat_id, ids=list(references))
        fresh_items = {message.id: _reference_media(message) for message in refreshed if message is not None}
        for message_id, item in references.items():
            fresh = fresh_items.get(message_id)
            if type(fresh) is not type(item) or fresh.id != item.id or not fresh.file_reference:
                raise error
        for message_id, item in references.items():
            item.file_reference = fresh_items[message_id].file_reference

    return await operation()


async def copy_message(
    client,
    target_chat_id: int,
    message,
    *,
    reply_to: _tl_types.InputReplyToMessage | None = None,
    disable_notification: bool = False,
) -> object:
    return await retry_with_fresh_media(
        client,
        [message],
        partial(
            _copy_message, client, target_chat_id, message, reply_to=reply_to, disable_notification=disable_notification
        ),
    )


async def _copy_message(
    client,
    target_chat_id: int,
    message,
    *,
    reply_to: _tl_types.InputReplyToMessage | None = None,
    disable_notification: bool = False,
) -> object:
    """
    Скопировать сообщение без заголовка «Переслано из».

    Для текстовых сообщений — send_message с formatting_entities.
    Для медиа — send_file с formatting_entities (caption_entities).

    :param client: TelegramClient (userbot).
    :param target_chat_id: Чат-получатель (chat_id агрегатора).
    :param message: Объект сообщения Telethon.
    :param reply_to: Ссылка на сообщение и данные цитаты.
    :param disable_notification: True — без звука.
    :return: Отправленное сообщение Telethon.
    """
    if reply_to is not None:
        peer = await client.get_input_entity(target_chat_id)
        fields = dict(
            peer=peer,
            message=msg_text(message) or "",
            entities=msg_entities(message) or [],
            silent=disable_notification,
            reply_to=reply_to,
        )
        if msg_has_media(message):
            request = SendMediaRequest(media=_tl_utils.get_input_media(message.media), **fields)
        else:
            request = SendMessageRequest(no_webpage=True, **fields)

        try:
            result = await client(request)
        except _tl_errors.BadRequestError as error:
            if is_expired_file_reference(error):
                raise
            # Telegram can reject quotes after the parent was rewritten.
            if reply_to.quote_text:
                request.reply_to.quote_text = None
                request.reply_to.quote_entities = None
                request.reply_to.quote_offset = None
                try:
                    result = await client(request)
                except _tl_errors.BadRequestError as error:
                    if is_expired_file_reference(error):
                        raise
                else:
                    return client._get_response_message(request, result, peer)
        else:
            return client._get_response_message(request, result, peer)

    if not msg_has_media(message):
        return await client.send_message(
            entity=target_chat_id,
            message=msg_text(message) or "",
            formatting_entities=msg_entities(message) or [],
            parse_mode=None,
            link_preview=False,
            silent=disable_notification,
        )

    return await client.send_file(
        entity=target_chat_id,
        file=message.media,
        caption=msg_text(message),
        formatting_entities=msg_entities(message) or [],
        parse_mode=None,
        silent=disable_notification,
    )


async def forward_messages(
    client,
    target_chat_id: int,
    source_chat_id: int,
    message_ids: list[int],
    *,
    disable_notification: bool = False,
) -> list:
    """
    Переслать список сообщений с заголовком «Переслано из».

    :return: Список пересланных сообщений Telethon.
    """
    return await client.forward_messages(
        entity=target_chat_id,
        messages=message_ids,
        from_peer=source_chat_id,
        silent=disable_notification,
    )


# ---------------------------------------------------------------------------
# Медиа-группы (raw TL для сохранения entities)
# ---------------------------------------------------------------------------


def _get_album_input_media(message):
    """
    Преобразовать медиа сообщения в InputMedia для SendMultiMedia.

    Сохраняет spoiler-атрибут (если есть).
    """
    media = message.media
    if media is None:
        raise ValueError(f"Message {message.id} has no media")

    spoiler: bool = getattr(media, "spoiler", False) or False

    if isinstance(media, _tl_types.MessageMediaPhoto):
        return _tl_types.InputMediaPhoto(
            id=_tl_utils.get_input_photo(media.photo),
            spoiler=spoiler,
        )

    if isinstance(media, _tl_types.MessageMediaDocument):
        return _tl_types.InputMediaDocument(
            id=_tl_utils.get_input_document(media.document),
            spoiler=spoiler,
        )

    # Fallback для других медиа-типов (без поддержки spoiler)
    return _tl_utils.get_input_media(media)


async def send_album_with_entities(
    client,
    target_chat_id: int,
    messages: list,
    *,
    disable_notification: bool = False,
) -> list:
    return await retry_with_fresh_media(
        client,
        messages,
        partial(_send_album_with_entities, client, target_chat_id, messages, disable_notification=disable_notification),
    )


async def _send_album_with_entities(
    client,
    target_chat_id: int,
    messages: list,
    *,
    disable_notification: bool = False,
) -> list:
    """
    Отправить медиа-группу с сохранением entities (caption_entities) для каждого сообщения.

    Использует низкоуровневый SendMultiMediaRequest.

    :param client: TelegramClient (userbot).
    :param target_chat_id: Чат-получатель.
    :param messages: Список сообщений Telethon (уже обработанных: cleanup, header).
    :param disable_notification: True — без звука.
    :return: Список отправленных сообщений Telethon.
    """
    peer = await client.get_input_entity(target_chat_id)

    multi_media = [
        _InputSingleMedia(
            media=_get_album_input_media(msg),
            random_id=_random.randrange(-(2**63), 2**63),
            message=msg_text(msg) or "",
            entities=msg_entities(msg) or [],
        )
        for msg in messages
    ]

    request = _SendMultiMediaRequest(
        peer=peer,
        multi_media=multi_media,
        silent=disable_notification,
    )
    result = await client(request)

    random_ids = [item.random_id for item in multi_media]
    return client._get_response_message(random_ids, result, peer)


def tl_message_to_dict(message) -> dict:
    """Сериализовать сообщение, сохранив служебные поля истории."""
    snapshot = json.loads(message.to_json()) if isinstance(message, _tl_types.Message) else {}
    return {
        **snapshot,
        "id": message.id,
        "date": message.date.isoformat() if message.date else None,
        "edit_date": message.edit_date.isoformat() if getattr(message, "edit_date", None) else None,
        "text": msg_text(message),
        "chat_id": getattr(message, "chat_id", None),
        "grouped_id": getattr(message, "grouped_id", None),
        "is_media": msg_has_media(message),
    }


async def edit_message_with_entities(
    client,
    chat_id: int,
    msg_id: int,
    text: str,
    entities: list,
    media=None,
) -> None:
    """
    Отредактировать текст/подпись сообщения с сохранением entities.

    Использует низкоуровневый EditMessageRequest.

    :param client: TelegramClient (userbot).
    :param chat_id: Чат с сообщением.
    :param msg_id: ID редактируемого сообщения.
    :param text: Новый текст/подпись.
    :param entities: Новые entities.
    :param media: InputMedia если нужно заменить медиа, иначе None.
    """
    peer = await client.get_input_entity(chat_id)

    await client(
        _EditMessageRequest(
            peer=peer,
            id=msg_id,
            message=text or "",
            entities=entities or [],
            media=media,
            no_webpage=True,
        )
    )
