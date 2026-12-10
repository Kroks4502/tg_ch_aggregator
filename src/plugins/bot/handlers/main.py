from datetime import UTC, datetime

from aiogram.types import Message
from aiogram.types import User as AiogramUser

from db import AsyncSessionLocal
from models import GlobalSettings, User
from plugins.bot import router
from plugins.bot.constants.commands import CANCEL_TEXT, START_TEXT
from plugins.bot.constants.text import MAIN_MENU_TEXT
from plugins.bot.menu import Menu


@router.command(commands=[START_TEXT, CANCEL_TEXT])
async def main_menu_by_command(message: Message, menu: Menu):
    await _update_or_create_user(message.from_user)
    await _set_main_menu_buttons(menu)
    return MAIN_MENU_TEXT


@router.page(path=r"^/", admin_only=False)
async def main_menu_by_button(menu: Menu):
    await _set_main_menu_buttons(menu)
    return MAIN_MENU_TEXT


async def _set_main_menu_buttons(menu: Menu):
    if await menu.is_admin_user():
        menu.add_button.categories()
        menu.add_button.sources()
        menu.add_button.alert_rules(user_id=menu.user.id)
        menu.add_button.messages_histories()
        menu.add_button.statistics()
        menu.add_button.filters()

        async with AsyncSessionLocal() as session:
            gs = await session.get(GlobalSettings, "cleanup_list")
        amount_cleanups = gs.value if gs else []
        menu.add_button.cleanups(amount=len(amount_cleanups))

        menu.add_button.options()


async def _update_or_create_user(user: AiogramUser):
    async with AsyncSessionLocal() as session:
        user_obj = await session.get(User, user.id)
        if user_obj:
            user_obj.last_interaction_at = datetime.now(UTC)
            session.add(user_obj)
        else:
            session.add(User(id=user.id, username=user.username or str(user.id)))
        await session.commit()


@router.page(path=r"·/", admin_only=False)
async def empty():
    """Обработчик для пустой кнопки"""
