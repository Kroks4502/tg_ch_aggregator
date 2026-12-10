from aiogram.types import Message
from sqlalchemy import select

from db import AsyncSessionLocal
from models import GlobalSettings, Source
from plugins.bot import router, validators
from plugins.bot.handlers.cleanup.common.utils import (
    get_cleanup_menu_success_text,
    get_dialog_enter_pattern_text,
)
from plugins.bot.menu import Menu


@router.wait_input(send_to_admins=True)
async def add_cleanup_regex_waiting_input(
    message: Message,
    menu: Menu,
):
    pattern = str(message.text)
    validators.is_valid_pattern(pattern)

    source_id = menu.path.get_value("s")
    async with AsyncSessionLocal() as session:
        if source_id:
            source_obj = await session.scalar(
                select(Source).where(Source.id == source_id, Source.is_deleted.is_(False))
            )
            source_obj.cleanup_list = list(source_obj.cleanup_list) + [pattern]
            session.add(source_obj)
        else:
            gs = await session.get(GlobalSettings, "cleanup_list")
            if gs is None:
                gs = GlobalSettings(key="cleanup_list", value=[])
                session.add(gs)
            gs.value = list(gs.value) + [pattern]
            session.add(gs)
        await session.commit()

    return await get_cleanup_menu_success_text(
        source_id=source_id,
        pattern=pattern,
        action="добавлен",
    )


@router.page(
    path=r"/cl/:add/",
    reply=True,
    add_wait_for_input=add_cleanup_regex_waiting_input,
)
async def add_cleanup_regex(menu: Menu):
    source_id = menu.path.get_value("s")
    return await get_dialog_enter_pattern_text(
        source_id=source_id,
        action="добавляешь",
    )
