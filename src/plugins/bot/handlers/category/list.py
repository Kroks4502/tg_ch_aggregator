from sqlalchemy import func, select

from db import AsyncSessionLocal
from models import Category, Source
from plugins.bot import router
from plugins.bot.handlers.category.common.utils import get_category_menu_text
from plugins.bot.menu import Menu
from utils.menu import ButtonData


@router.page(path=r"/c/", pagination=True)
async def list_category(menu: Menu):
    if await menu.is_admin_user():
        menu.add_button.add()

    async with AsyncSessionLocal() as session:
        count_subq = (
            select(Source.category_id, func.count(Source.id).label("amount"))
            .where(Source.is_deleted.is_(False))
            .group_by(Source.category_id)
            .subquery()
        )
        total = await session.scalar(select(func.count()).select_from(Category))
        pagination = menu.set_pagination(total_items=total)

        rows = (
            await session.execute(
                select(Category.id, Category.title, func.coalesce(count_subq.c.amount, 0).label("amount"))
                .outerjoin(count_subq, Category.id == count_subq.c.category_id)
                .order_by(Category.title)
                .offset(pagination.offset)
                .limit(pagination.size)
            )
        ).all()

    menu.add_rows_from_data(
        data=[ButtonData(r.title, r.id, r.amount) for r in rows],
    )

    return await get_category_menu_text()
