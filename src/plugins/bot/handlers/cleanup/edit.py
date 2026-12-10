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
async def edit_cleanup_regex_wait_input(
    message: Message,
    menu: Menu,
):
    validators.is_text(message)
    pattern_new = str(message.text)
    validators.is_valid_pattern(pattern_new)

    cleanup_id = menu.path.get_value("cl")
    source_id = menu.path.get_value("s")

    async with AsyncSessionLocal() as session:
        if source_id:
            source_obj = await session.scalar(
                select(Source).where(Source.id == source_id, Source.is_deleted.is_(False))
            )
            new_list = list(source_obj.cleanup_list)
            pattern_old = new_list[cleanup_id]
            new_list[cleanup_id] = pattern_new
            source_obj.cleanup_list = new_list
            session.add(source_obj)
        else:
            gs = await session.get(GlobalSettings, "cleanup_list")
            new_list = list(gs.value)
            pattern_old = new_list[cleanup_id]
            new_list[cleanup_id] = pattern_new
            gs.value = new_list
            session.add(gs)
        await session.commit()

    return await get_cleanup_menu_success_text(
        source_id=source_id,
        pattern=pattern_old,
        action=f"изменен на `{pattern_new}`",
    )


@router.page(
    path=r"/cl/\d+/:edit/",
    reply=True,
    add_wait_for_input=edit_cleanup_regex_wait_input,
)
async def edit_cleanup_regex(menu: Menu):
    cleanup_id = menu.path.get_value("cl")
    source_id = menu.path.get_value("s")

    async with AsyncSessionLocal() as session:
        if source_id:
            source_obj = await session.scalar(
                select(Source).where(Source.id == source_id, Source.is_deleted.is_(False))
            )
            pattern = source_obj.cleanup_list[cleanup_id]
        else:
            gs = await session.get(GlobalSettings, "cleanup_list")
            pattern = gs.value[cleanup_id]

    return await get_dialog_enter_pattern_text(
        source_id=source_id,
        action="изменяешь",
        pattern=pattern,
    )
