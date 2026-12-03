from sqlalchemy import func, select

from db import AsyncSessionLocal
from models import Category, Source
from plugins.bot import router
from plugins.bot.handlers.source.common.constants import (
    QUESTION_SELECT_NEW_CATEGORY,
    SINGULAR_SOURCE_TITLE,
)
from plugins.bot.handlers.source.common.utils import (
    get_source_menu_success_text,
    get_source_menu_text,
)
from plugins.bot.menu import Menu
from plugins.bot.utils.links import get_channel_formatted_link
from utils.menu import ButtonData


@router.page(path=r"/s/-\d+/:edit/nc/")
async def edit_source_category(menu: Menu):
    source_id = menu.path.get_value("s")

    async with AsyncSessionLocal() as session:
        source_obj = await session.scalar(
            select(Source).where(Source.id == source_id, Source.is_deleted.is_(False))
        )

        source_count_subq = (
            select(Source.category_id, func.count(Source.id).label("amount"))
            .where(Source.is_deleted.is_(False))
            .group_by(Source.category_id)
            .subquery()
        )
        rows = (
            await session.execute(
                select(
                    Category.id,
                    Category.title,
                    func.coalesce(source_count_subq.c.amount, 0).label("amount"),
                )
                .outerjoin(source_count_subq, Category.id == source_count_subq.c.category_id)
                .where(Category.id != source_obj.category_id)
                .order_by(Category.title)
            )
        ).all()

    menu.add_rows_from_data(
        data=[ButtonData(r.title, r.id, r.amount) for r in rows],
    )

    return await get_source_menu_text(
        title=SINGULAR_SOURCE_TITLE,
        source_id=source_id,
        category_id=source_obj.category_id,
        alias=source_obj.title_alias,
        is_rewrite=source_obj.is_rewrite,
        question=QUESTION_SELECT_NEW_CATEGORY,
    )


@router.page(path=r"/s/-\d+/:edit/nc/-\d+/", send_to_admins=True, back_step=2)
async def set_source_category(menu: Menu):
    source_id = menu.path.get_value("s")
    new_category_id = menu.path.get_value("nc")

    async with AsyncSessionLocal() as session:
        source_obj = await session.scalar(
            select(Source).where(Source.id == source_id, Source.is_deleted.is_(False))
        )
        source_obj.category_id = new_category_id
        session.add(source_obj)
        await session.commit()

    menu.path.set_value("c", new_category_id)

    cat_link = await get_channel_formatted_link(new_category_id)
    return await get_source_menu_success_text(
        source_id=source_id,
        action=f"перенесен в категорию **{cat_link}**",
    )
