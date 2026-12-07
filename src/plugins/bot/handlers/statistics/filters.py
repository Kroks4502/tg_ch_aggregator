from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from db import AsyncSessionLocal
from filter_types import FILTER_TYPES_BY_ID
from plugins.bot import menu_params as g_params
from plugins.bot import router
from plugins.bot.handlers.statistics.common.constants import (
    STATISTIC_FILTER_ANTI_TOP_10,
    STATISTIC_FILTER_COMMON_TITLE,
    STATISTIC_FILTER_DATA_NOT_FOUND,
    STATISTIC_FILTER_LINE,
    STATISTIC_FILTER_TITLE,
    STATISTIC_FILTER_TOP_10,
)
from plugins.bot.menu import Menu
from plugins.bot.menu_text import get_menu_text

INTERVAL_BUTTONS_DATA = {
    1: ("1d", "../1"),
    7: ("7d", "../7"),
    14: ("14d", "../14"),
    30: ("1m", "../30"),
    60: ("2m", "../60"),
    90: ("3m", "../90"),
    180: ("6m", "../180"),
    365: ("1y", "../365"),
}

_TOP_SQL = text("""
    SELECT f.id, f.pattern, f.type, COUNT(mh.id) AS c
    FROM filter f
    JOIN message_history mh ON mh.filter_id = f.id
        AND mh.created_at >= :interval
        AND mh.repeat_history_id IS NULL
        AND (CAST(:source_id AS bigint) IS NULL OR mh.source_id = :source_id)
    GROUP BY f.id
    ORDER BY c DESC
    LIMIT 10
""")

_ANTI_TOP_SQL = text("""
    SELECT f.id, f.pattern, f.type
    FROM filter f
    WHERE NOT EXISTS (
        SELECT 1 FROM message_history mh
        WHERE mh.filter_id = f.id
          AND mh.created_at >= :interval
          AND mh.repeat_history_id IS NULL
    )
    AND (CAST(:source_id AS bigint) IS NULL OR f.source_id = :source_id)
    LIMIT 10
""")


@router.page(path=r"/stat/f/d/\d+/", back_step=3)
async def filter_history_statistics(menu: Menu):
    source_id = menu.path.get_value("s")
    days = menu.path.get_value("d")

    menu.add_row_many_buttons(*(bt_data for day, bt_data in INTERVAL_BUTTONS_DATA.items() if day != days))

    return get_menu_text(
        title=(STATISTIC_FILTER_TITLE if source_id else STATISTIC_FILTER_COMMON_TITLE).format(days),
        params=(await g_params.source(source_id),) if source_id else None,
        content=await get_content(days, source_id),
    )


async def get_content(days: int, source_id: int | None) -> str:
    content_items = []
    interval = datetime.now(UTC) - timedelta(days=days)
    if top_10 := await get_top_10(interval, source_id=source_id):
        content_items.append(STATISTIC_FILTER_TOP_10.format(top_10))

    if anti_top := await get_anti_top_10(interval, source_id=source_id):
        content_items.append(STATISTIC_FILTER_ANTI_TOP_10.format(anti_top))

    if content_items:
        return "\n\n".join(content_items)

    return STATISTIC_FILTER_DATA_NOT_FOUND


async def get_top_10(interval: datetime, source_id: int | None) -> str:
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(_TOP_SQL, dict(interval=interval, source_id=source_id))).all()

    lines = []
    for row in rows:
        lines.append(
            STATISTIC_FILTER_LINE.format(
                amount=row.c,
                id=row.id,
                type=FILTER_TYPES_BY_ID.get(row.type),
                pattern=row.pattern,
            ),
        )
    return "\n".join(lines)


async def get_anti_top_10(interval: datetime, source_id: int | None) -> str:
    async with AsyncSessionLocal() as session:
        rows = (await session.execute(_ANTI_TOP_SQL, dict(interval=interval, source_id=source_id))).all()

    lines = []
    for row in rows:
        lines.append(
            STATISTIC_FILTER_LINE.format(
                amount=0,
                id=row.id,
                type=FILTER_TYPES_BY_ID.get(row.type),
                pattern=row.pattern,
            ),
        )
    return "\n".join(lines)
