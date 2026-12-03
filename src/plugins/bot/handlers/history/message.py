from sqlalchemy import text

from common.links import get_message_link
from common.text import get_shortened_text
from db import AsyncSessionLocal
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
        mh.category_id,
        mh.category_message_id,
        mh.category_message_rewritten,
        mh.edited_at,
        mh.deleted_at,
        mh.created_at,
        s.title AS source_title,
        c.title AS category_title
    FROM message_history mh
    JOIN source s ON s.id = mh.source_id
    JOIN category c ON c.id = mh.category_id
    WHERE 1=1
"""

_COUNT_SQL = """
    SELECT COUNT(*) FROM message_history mh
    JOIN source s ON s.id = mh.source_id
    JOIN category c ON c.id = mh.category_id
    WHERE 1=1
"""


@router.page(path=r"/mh/", pagination=True)
async def message_history(menu: Menu):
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
        where_extra = " AND mh.category_id = :category_id"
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
    for item in rows:
        text_items.append(
            f"{'🏞' if item.source_media_group_id else '🗞'}"
            f"{'>📝' if item.edited_at else ''}"
            f"{'>🗑' if item.deleted_at else ''}"
            f" [{get_shortened_text(item.source_title, 30)}]"
            f"({get_message_link(item.source_id, item.source_message_id)})\n"
            f"✅{'>🖨' if item.category_message_rewritten else ''}"
            f"{'>🗑' if item.deleted_at else ''}"
            f" [{get_shortened_text(item.category_title, 30)}]"
            f"({get_message_link(item.category_id, item.category_message_id)})\n"
            f"__{item.source_message_id} {item.created_at.strftime('%Y.%m.%d, %H:%M:%S')}__"
        )

    return (
        f"**История сообщений{start_text}**\n\n"
        + "\n\n".join(text_items)
        + f"\n\nВсего: **{pagination.total_items}**"
    )
