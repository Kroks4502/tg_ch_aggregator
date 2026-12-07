import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from telethon import types

from filter_types import FilterType
from models import Filter
from plugins.user.sources_monitoring.common import get_filter_id_or_none
from plugins.user.utils.inspector import FilterInspector


@pytest.mark.parametrize(
    "entity_type, filter_type, token",
    [
        (types.MessageEntityHashtag, FilterType.HASHTAG, "#promo"),
        (types.MessageEntityUrl, FilterType.URL, "https://example.test"),
    ],
)
def test_entity_filters_match_after_emoji(entity_type, filter_type, token):
    message = SimpleNamespace(message=f"😀 {token} end", media=None)
    rule = Filter(type=filter_type.value, pattern=f"^{re.escape(token)}$")
    entity = entity_type(offset=3, length=len(token))

    assert FilterInspector(message, source_id=1, filters=[rule]).check_entities(entity) is rule


@pytest.mark.parametrize(
    "media, expected",
    [
        (None, "TEXT"),
        (types.MessageMediaPhoto(photo=types.PhotoEmpty(1)), "CAPTION"),
        (types.MessageMediaWebPage(types.WebPageEmpty(1)), "TEXT"),
    ],
)
def test_message_type_keeps_text_and_captions_distinct(media, expected):
    message = SimpleNamespace(message="content", text="content", media=media)
    rules = [Filter(type=FilterType.MESSAGE_TYPE.value, pattern=name) for name in ("TEXT", "CAPTION")]

    assert FilterInspector(message, source_id=1, filters=rules).check_message_type().pattern == expected


@pytest.mark.parametrize(
    "text, filter_id",
    [("noise", 1), ("ALLOWED spam", 2), ("allowed #promo", 3), ("allowed normal", None)],
)
async def test_filter_precedence_from_allowlist_to_entities(mocker, text, filter_id):
    entities = [types.MessageEntityHashtag(offset=8, length=6)] if "#promo" in text else []
    message = SimpleNamespace(message=text, entities=entities, media=None)
    rules = [
        Filter(id=3, type=FilterType.HASHTAG.value, pattern=r"^#promo$"),
        Filter(id=2, type=FilterType.TEXT.value, pattern="spam"),
        Filter(id=1, type=FilterType.ONLY_WHITE_TEXT.value, pattern="^allowed"),
    ]
    db = mocker.patch("plugins.user.utils.inspector.AsyncSessionLocal").return_value.__aenter__.return_value
    db.scalars = AsyncMock(return_value=Mock(all=Mock(return_value=rules)))

    assert await get_filter_id_or_none(message, source_id=1) == filter_id


@pytest.mark.parametrize("kind", ["audio", "voice", "video", "video_note", "sticker", "gif"])
def test_document_filter_excludes_specialized_media(kind):
    message = SimpleNamespace(message="", media=object(), document=object())
    rule = Filter(type=FilterType.MESSAGE_TYPE.value, pattern="DOCUMENT")
    inspector = FilterInspector(message, source_id=1, filters=[rule])
    assert inspector.check_message_type() is rule

    setattr(message, kind, message.document)
    assert inspector.check_message_type() is None
