from sqlalchemy import text

from common.links import get_message_link
from common.text import get_shortened_text
from db import AsyncSessionLocal
from filter_types import FILTER_TYPES_BY_ID
from plugins.bot import router
from plugins.bot.constants.settings import DEFAULT_NUM_ITEMS_ON_TEXT
from plugins.bot.menu import Menu
from plugins.bot.utils.links import get_channel_formatted_link

_BASE_SQL = """
    SELECT
        mh.id,
        mh.source_id,
        mh.source_message_id,
        mh.source_media_group_id,
        mh.created_at,
        s.title AS source_title,
        f.source_id AS filter_source_id,
        f.type AS filter_type,
        f.pattern AS filter_pattern
    FROM message_history mh
    LEFT JOIN source s ON s.id = mh.source_id
    JOIN filter f ON f.id = mh.filter_id
    WHERE mh.filter_id IS NOT NULL
"""

_COUNT_SQL = """
    SELECT COUNT(*) FROM message_history mh
    LEFT JOIN source s ON s.id = mh.source_id
    JOIN filter f ON f.id = mh.filter_id
    WHERE mh.filter_id IS NOT NULL
"""


@router.page(path=r"/fh/", pagination=True)
async def filter_history(menu: Menu):
    where_extra = ""
    params: dict = {}

    start_text = ""
    if source_id := menu.path.get_value("s"):
        src_link = await get_channel_formatted_link(source_id)
        start_text = f" источника {src_link}"
        where_extra = " AND mh.source_id = :source_id"
        params["source_id"] = source_id
    elif category_id := menu.path.get_value("c"):
        cat_link = await get_channel_formatted_link(category_id)
        start_text = f" категории {cat_link}"
        where_extra = " AND s.category_id = :category_id"
        params["category_id"] = category_id

    async with AsyncSessionLocal() as session:
        total = (await session.execute(text(_COUNT_SQL + where_extra), params)).scalar()
        pagination = menu.set_pagination(total_items=total, size=DEFAULT_NUM_ITEMS_ON_TEXT)

        rows = (
            await session.execute(
                text(_BASE_SQL + where_extra + " ORDER BY mh.id DESC LIMIT :limit OFFSET :offset"),
                {**params, "limit": pagination.size, "offset": pagination.offset},
            )
        ).all()

    text_items = []
    for f in rows:
        text_items.append(
            f"{'🏞' if f.source_media_group_id else '🗞'}"
            f"[{get_shortened_text(f.source_title, 30)}]"
            f"({get_message_link(f.source_id, f.source_message_id)})\n"
            f"**{'П' if f.filter_source_id else 'O'}** "
            f"**{FILTER_TYPES_BY_ID.get(f.filter_type)}** "
            f"`{f.filter_pattern}`\n"
            f"__{f.source_message_id} {f.created_at.strftime('%Y.%m.%d, %H:%M:%S')}__"
        )

    return (
        f"**Отфильтрованные сообщения{start_text}**\n\n"
        + "\n\n".join(text_items)
        + f"\n\nВсего: **{pagination.total_items}**"
    )
