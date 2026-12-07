import logging
import re
from typing import Iterable

from sqlalchemy import or_, select
from telethon.helpers import add_surrogate, del_surrogate
from telethon.tl.types import (
    MessageEntityBankCard,
    MessageEntityBlockquote,
    MessageEntityBold,
    MessageEntityBotCommand,
    MessageEntityCashtag,
    MessageEntityCode,
    MessageEntityCustomEmoji,
    MessageEntityEmail,
    MessageEntityHashtag,
    MessageEntityItalic,
    MessageEntityMention,
    MessageEntityMentionName,
    MessageEntityPhone,
    MessageEntityPre,
    MessageEntitySpoiler,
    MessageEntityStrike,
    MessageEntityTextUrl,
    MessageEntityUnderline,
    MessageEntityUnknown,
    MessageEntityUrl,
)

from db import AsyncSessionLocal
from filter_types import FilterMessageType, FilterType
from models import Filter
from plugins.user.utils.telethon_helpers import msg_has_media, msg_text

_ENTITY_TYPE_MAP: dict[str, type] = {
    "MENTION": MessageEntityMention,
    "HASHTAG": MessageEntityHashtag,
    "CASHTAG": MessageEntityCashtag,
    "BOT_COMMAND": MessageEntityBotCommand,
    "URL": MessageEntityUrl,
    "EMAIL": MessageEntityEmail,
    "PHONE_NUMBER": MessageEntityPhone,
    "BOLD": MessageEntityBold,
    "ITALIC": MessageEntityItalic,
    "UNDERLINE": MessageEntityUnderline,
    "STRIKETHROUGH": MessageEntityStrike,
    "SPOILER": MessageEntitySpoiler,
    "CODE": MessageEntityCode,
    "PRE": MessageEntityPre,
    "BLOCKQUOTE": MessageEntityBlockquote,
    "TEXT_LINK": MessageEntityTextUrl,
    "TEXT_MENTION": MessageEntityMentionName,
    "BANK_CARD": MessageEntityBankCard,
    "CUSTOM_EMOJI": MessageEntityCustomEmoji,
    "UNKNOWN": MessageEntityUnknown,
}


def _get_msg_type_attr(message, attr_name: str):
    if attr_name == "text":
        return msg_text(message) if not msg_has_media(message) else None
    if attr_name == "caption":
        return msg_text(message) if msg_has_media(message) else None
    if attr_name == "document":
        return (
            message.document
            if msg_has_media(message)
            and not any(
                getattr(message, kind, None) for kind in ("audio", "voice", "video", "video_note", "sticker", "gif")
            )
            else None
        )
    return getattr(message, attr_name, None)


class FilterInspector:
    def __init__(self, message, source_id: int, filters: list[Filter]):
        self._message = message
        self._text = msg_text(message)
        self._source_id = source_id
        self._filters = filters

    @classmethod
    async def create(cls, message, source_id: int) -> "FilterInspector":
        async with AsyncSessionLocal() as session:
            filters = (
                await session.scalars(
                    select(Filter).where(or_(Filter.source_id == source_id, Filter.source_id.is_(None)))
                )
            ).all()
        return cls(message, source_id, list(filters))

    def check_message_type(self) -> Filter | None:
        for filter_obj in self._get_filters(FilterType.MESSAGE_TYPE):
            try:
                attr_name = FilterMessageType[filter_obj.pattern].value[1]
                if _get_msg_type_attr(self._message, attr_name):
                    return filter_obj
            except (AttributeError, KeyError) as e:
                logging.error(e, exc_info=True)
        return None

    def check_white_text(self) -> Filter | None:
        for filter_obj in self._get_filters(FilterType.ONLY_WHITE_TEXT):
            if not self._search(filter_obj.pattern, self._text):
                return filter_obj
        return  # noqa: R502

    def check_text(self) -> Filter | None:
        for filter_obj in self._get_filters(FilterType.TEXT):
            if self._search(filter_obj.pattern, self._text):
                return filter_obj
        return  # noqa: R502

    def check_entities(self, entity) -> Filter | None:
        if result := self._check_entity_type(entity):
            return result

        if isinstance(entity, MessageEntityHashtag):
            return self._check_hashtag(entity)
        if isinstance(entity, MessageEntityTextUrl):
            return self._check_text_link(entity)
        if isinstance(entity, MessageEntityUrl):
            return self._check_url(entity)
        return  # noqa: R502

    def _check_entity_type(self, entity) -> Filter | None:
        for filter_obj in self._get_filters(FilterType.ENTITY_TYPE):
            cls = _ENTITY_TYPE_MAP.get(filter_obj.pattern.upper())
            if cls and isinstance(entity, cls):
                return filter_obj
        return  # noqa: R502

    def _check_hashtag(self, entity) -> Filter | None:
        for filter_obj in self._get_filters(FilterType.HASHTAG):
            if self._search(filter_obj.pattern, self._entity_text(entity)):
                return filter_obj
        return  # noqa: R502

    def _check_text_link(self, entity) -> Filter | None:
        for filter_obj in self._get_filters(FilterType.URL):
            if self._search(filter_obj.pattern, entity.url):
                return filter_obj
        return  # noqa: R502

    def _check_url(self, entity) -> Filter | None:
        for filter_obj in self._get_filters(FilterType.URL):
            if self._search(filter_obj.pattern, self._entity_text(entity)):
                return filter_obj
        return  # noqa: R502

    def _entity_text(self, entity) -> str:
        # Telegram entity offsets count UTF-16 code units.
        text = add_surrogate(self._text or "")
        return del_surrogate(text[entity.offset : entity.offset + entity.length])

    def _get_filters(self, f_type: FilterType) -> Iterable[Filter]:
        return [f for f in self._filters if f.type == f_type.value]

    @staticmethod
    def _search(pattern: str, string: str):
        return re.search(pattern, string, flags=re.IGNORECASE)
