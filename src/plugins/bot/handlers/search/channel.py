from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
)
from sqlalchemy import text

from clients import dispatcher
from common.menu_paths import CATEGORY_DETAIL_PATH, SOURCE_DETAIL_PATH
from db import AsyncSessionLocal
from plugins.bot.middlewares.admin import _is_admin_cached

MAX_INLINE_ITEMS = 10

_UNION_SQL = """
    SELECT id, title, 'source' AS type
    FROM source
    WHERE is_deleted = FALSE
    UNION
    SELECT id, title, 'category' AS type
    FROM category
"""


@dispatcher.inline_query()
async def search_channel(inline_query: InlineQuery):
    if not await _is_admin_cached(inline_query.from_user.id):
        await inline_query.answer([], cache_time=1)
        return

    offset = int(inline_query.offset) if inline_query.offset else 0

    where = ""
    params: dict = {"limit": MAX_INLINE_ITEMS, "offset": offset}
    if inline_query.query:
        where = " WHERE title ILIKE :query"
        params["query"] = f"%{inline_query.query}%"

    sql = text(
        f"SELECT id, title, type FROM ({_UNION_SQL}) sub"
        + where
        + " ORDER BY title LIMIT :limit OFFSET :offset"
    )

    async with AsyncSessionLocal() as session:
        rows = (await session.execute(sql, params)).all()

    await inline_query.answer(
        [
            InlineQueryResultArticle(
                id=str(item.id),
                title=item.title,
                input_message_content=InputTextMessageContent(message_text=item.title),
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            (
                                InlineKeyboardButton(
                                    text="Открыть",
                                    callback_data=CATEGORY_DETAIL_PATH.format(category_id=item.id) + "?new",
                                )
                                if item.type == "category"
                                else InlineKeyboardButton(
                                    text="Открыть",
                                    callback_data=SOURCE_DETAIL_PATH.format(source_id=item.id) + "?new",
                                )
                            )
                        ]
                    ]
                ),
            )
            for item in rows
        ],
        cache_time=1,
        next_offset=str(offset + MAX_INLINE_ITEMS),
    )
