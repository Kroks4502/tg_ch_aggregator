from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from db import AsyncSessionLocal
from plugins.bot import menu_params as g_params
from plugins.bot import router
from plugins.bot.menu import Menu
from plugins.bot.menu_text import get_menu_text

STATISTIC_TMPL = """сообщений —  | день | нед. | месяц
- отправлено |{fdw_1d:5} |{fdw_7d:5} |{fdw_30d:6}
- отредакт.  |{edited_1d:5} |{edited_7d:5} |{edited_30d:6}
- отфильтр.  |{filtered_1d:5} |{filtered_7d:5} |{filtered_30d:6}
- удалено    |{deleted_1d:5} |{deleted_7d:5} |{deleted_30d:6}
- с ошибками |{errors_1d:5} |{errors_7d:5} |{errors_30d:6}"""

STATISTIC_TITLE = "Статистика сообщений"
COMMON_STATISTIC_TITLE = f"Общая {STATISTIC_TITLE.lower()}"

_STAT_SQL = text("""
WITH counts AS (
    SELECT
        created_at,
        edited_at,
        filter_id,
        deleted_at,
        data#>>'{first_message,exception,level}' AS first_msg_exc_lvl,
        data#>>'{last_message_with_error,exception,level}' AS last_msg_exc_lvl
    FROM message_history
    WHERE created_at >= :interval_30d
      AND repeat_history_id IS NULL
      AND (CAST(:source_id AS bigint) IS NULL OR source_id = :source_id)
      AND (CAST(:category_id AS bigint) IS NULL OR category_id = :category_id)
)
SELECT
    COUNT(created_at) AS fdw_30d,
    COUNT(created_at) FILTER (WHERE created_at >= :interval_7d) AS fdw_7d,
    COUNT(created_at) FILTER (WHERE created_at >= :interval_1d) AS fdw_1d,
    COUNT(edited_at) AS edited_30d,
    COUNT(edited_at) FILTER (WHERE created_at >= :interval_7d) AS edited_7d,
    COUNT(edited_at) FILTER (WHERE created_at >= :interval_1d) AS edited_1d,
    COUNT(filter_id) AS filtered_30d,
    COUNT(filter_id) FILTER (WHERE created_at >= :interval_7d) AS filtered_7d,
    COUNT(filter_id) FILTER (WHERE created_at >= :interval_1d) AS filtered_1d,
    COUNT(deleted_at) AS deleted_30d,
    COUNT(deleted_at) FILTER (WHERE created_at >= :interval_7d) AS deleted_7d,
    COUNT(deleted_at) FILTER (WHERE created_at >= :interval_1d) AS deleted_1d,
    COUNT(*) FILTER (WHERE
        first_msg_exc_lvl IN ('WARNING', 'ERROR', 'CRITICAL')
        OR last_msg_exc_lvl IN ('WARNING', 'ERROR', 'CRITICAL')
    ) AS errors_30d,
    COUNT(*) FILTER (WHERE (
        first_msg_exc_lvl IN ('WARNING', 'ERROR', 'CRITICAL')
        OR last_msg_exc_lvl IN ('WARNING', 'ERROR', 'CRITICAL')
    ) AND created_at >= :interval_7d) AS errors_7d,
    COUNT(*) FILTER (WHERE (
        first_msg_exc_lvl IN ('WARNING', 'ERROR', 'CRITICAL')
        OR last_msg_exc_lvl IN ('WARNING', 'ERROR', 'CRITICAL')
    ) AND created_at >= :interval_1d) AS errors_1d
FROM counts
""")


@router.page(path=r"/stat/")
async def message_history_statistics(menu: Menu):
    source_id = menu.path.get_value("s")
    category_id = menu.path.get_value("c")

    params = None
    if source_id:
        params = (await g_params.source(source_id),)
    elif category_id:
        params = (await g_params.category(category_id),)

    menu.add_row_button("📊 Фильтры", "f/d/7")

    statistic_text = await get_statistic_text(source_id=source_id, category_id=category_id)
    return get_menu_text(
        title=STATISTIC_TITLE if source_id or category_id else COMMON_STATISTIC_TITLE,
        params=params,
        content=statistic_text,
    )


async def get_statistic_text(source_id=None, category_id=None) -> str:
    current_timestamp = datetime.now(UTC)
    params = dict(
        interval_30d=current_timestamp - timedelta(days=30),
        interval_7d=current_timestamp - timedelta(days=7),
        interval_1d=current_timestamp - timedelta(days=1),
        source_id=source_id,
        category_id=category_id,
    )

    async with AsyncSessionLocal() as session:
        row = (await session.execute(_STAT_SQL, params)).mappings().one()

    return f"`{STATISTIC_TMPL.format(**row)}`"
