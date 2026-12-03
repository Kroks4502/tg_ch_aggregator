from aiogram.types import CallbackQuery
from sqlalchemy import select

from clients import telethon_user_client
from db import AsyncSessionLocal
from models import Source
from plugins.bot import router
from plugins.bot.handlers.source.common.constants import (
    SUCCESS_ACTION_MODE_SWITCHING_TEXT,
)
from plugins.bot.handlers.source.common.utils import get_source_menu_success_text
from plugins.bot.menu import Menu


@router.page(path=r"/s/-\d+/:edit/:(on|off)_rewrite/", send_to_admins=True)
async def set_rewrite(menu: Menu, callback_query: CallbackQuery):
    source_id = menu.path.get_value("s")
    async with AsyncSessionLocal() as session:
        source_obj = await session.scalar(
            select(Source).where(Source.id == source_id, Source.is_deleted.is_(False))
        )

    if callback_query.data.endswith("on_rewrite/"):
        source_obj.is_rewrite = True
        mode = "перепечатывания"
    else:
        source_obj.is_rewrite = True
        mode = "пересылки"
        try:
            entity = await telethon_user_client.get_entity(source_id)
            if getattr(entity, "noforwards", False):
                mode += ", но канал запрещает пересылку сообщений! ⚠"
        except Exception:
            pass

    async with AsyncSessionLocal() as session:
        session.add(source_obj)
        await session.commit()

    return await get_source_menu_success_text(
        source_id=source_id,
        action=SUCCESS_ACTION_MODE_SWITCHING_TEXT.format(mode),
    )
