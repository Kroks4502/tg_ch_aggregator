from sqlalchemy import func, select

from db import AsyncSessionLocal
from models import Filter, Source
from plugins.bot import router
from plugins.bot.handlers.source.common.constants import PLURAL_SOURCE_TITLE
from plugins.bot.handlers.source.common.utils import get_source_menu_text
from plugins.bot.menu import Menu
from utils.menu import ButtonData


@router.page(path=r"/s/", pagination=True)
async def list_source(menu: Menu):
    category_id = menu.path.get_value("c")

    async with AsyncSessionLocal() as session:
        filter_count_subq = (
            select(Filter.source_id, func.count(Filter.id).label("count"))
            .group_by(Filter.source_id)
            .subquery()
        )
        base = (
            select(
                Source.id,
                Source.title,
                Source.title_alias,
                Source.cleanup_list,
                func.coalesce(filter_count_subq.c.count, 0).label("filter_count"),
            )
            .outerjoin(filter_count_subq, Source.id == filter_count_subq.c.source_id)
            .where(Source.is_deleted.is_(False))
        )
        if category_id:
            base = base.where(Source.category_id == category_id)

        base = base.order_by(Source.title)

        total = await session.scalar(select(func.count()).select_from(base.subquery()))
        pagination = menu.set_pagination(total_items=total)

        rows = (await session.execute(base.offset(pagination.offset).limit(pagination.size))).all()

    if category_id and await menu.is_admin_user():
        menu.add_button.add()

    menu.add_rows_from_data(
        data=[
            ButtonData(
                r.title_alias or r.title,
                r.id,
                r.filter_count + len(r.cleanup_list or []),
            )
            for r in rows
        ]
    )

    return await get_source_menu_text(
        title=PLURAL_SOURCE_TITLE,
        category_id=category_id,
    )
