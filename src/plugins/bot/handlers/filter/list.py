from sqlalchemy import func, select

from db import AsyncSessionLocal
from models import Filter
from plugins.bot import router
from plugins.bot.handlers.filter.common.constants import (
    ALL_PLURAL_FILTER_TITLE,
    PLURAL_COMMON_FILTER_TITLE,
    PLURAL_FILTER_TITLE,
)
from plugins.bot.handlers.filter.common.utils import get_filter_menu_text
from plugins.bot.menu import Menu
from utils.menu import ButtonData


@router.page(path=r"/f/", pagination=True, back_step=2)
async def list_filters(menu: Menu):
    filter_type_id = menu.path.get_value("ft")
    source_id = menu.path.get_value("s")

    if await menu.is_admin_user() and filter_type_id:
        menu.add_button.add()

    async with AsyncSessionLocal() as session:
        if filter_type_id:
            title_common = PLURAL_COMMON_FILTER_TITLE
            if source_id:
                base = select(Filter).where(
                    Filter.source_id == source_id, Filter.type == filter_type_id
                )
            else:
                base = select(Filter).where(
                    Filter.source_id.is_(None), Filter.type == filter_type_id
                )
        else:
            title_common = ALL_PLURAL_FILTER_TITLE
            base = select(Filter)

        total = await session.scalar(select(func.count()).select_from(base.subquery()))
        pagination = menu.set_pagination(total_items=total)

        rows = (
            await session.scalars(
                base.offset(pagination.offset).limit(pagination.size)
            )
        ).all()

    menu.add_rows_from_data(
        data=[ButtonData(i.pattern, i.id, 0) for i in rows],
    )

    return await get_filter_menu_text(
        title=PLURAL_FILTER_TITLE,
        title_common=title_common,
        source_id=source_id,
        filter_type_id=filter_type_id,
    )
