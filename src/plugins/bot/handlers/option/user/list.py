from sqlalchemy import desc, func, select

from clients import userbot_me_id
from db import AsyncSessionLocal
from models import User
from plugins.bot import router
from plugins.bot.constants import symbols
from plugins.bot.handlers.option.user.common.constants import PLURAL_USER_TITLE
from plugins.bot.menu import Menu
from plugins.bot.menu_text import get_menu_text
from utils.menu import ButtonData


@router.page(path=r"/u/", pagination=True)
async def list_users(menu: Menu):
    async with AsyncSessionLocal() as session:
        base = select(User).order_by(desc(User.is_admin), desc(User.last_interaction_at))
        total = await session.scalar(select(func.count()).select_from(base.subquery()))
        pagination = menu.set_pagination(total_items=total)
        rows = (await session.scalars(base.offset(pagination.offset).limit(pagination.size))).all()

    menu.add_rows_from_data(
        data=[ButtonData(_get_title_for_user(i), i.id, 0) for i in rows],
    )

    return get_menu_text(title=PLURAL_USER_TITLE)


def _get_title_for_user(user: User) -> str:
    symbol = ""

    if userbot_me_id == user.id:
        symbol = f"{symbols.USER_BOT} "
    elif user.is_admin:
        symbol = f"{symbols.ADMIN} "

    return f"{symbol} {user.username}"
