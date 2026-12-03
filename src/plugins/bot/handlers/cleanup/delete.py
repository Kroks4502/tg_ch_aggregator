from sqlalchemy import select

from db import AsyncSessionLocal
from models import GlobalSettings, Source
from plugins.bot import router
from plugins.bot.handlers.cleanup.common.constants import QUESTION_CONF_DEL
from plugins.bot.handlers.cleanup.common.utils import (
    get_cleanup_menu_success_text,
    get_cleanup_menu_text,
)
from plugins.bot.menu import Menu


@router.page(path=r"/cl/\d+/:delete/")
async def cleanup_regex_deletion_confirmation(menu: Menu):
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

    menu.add_button.confirmation_delete()

    return await get_cleanup_menu_text(
        source_id=source_id,
        pattern=pattern,
        question=QUESTION_CONF_DEL,
    )


@router.page(path=r"/cl/\d+/:delete/:y/", back_step=3, send_to_admins=True)
async def delete_cleanup_regex(menu: Menu):
    cleanup_id = menu.path.get_value("cl")
    source_id = menu.path.get_value("s")

    async with AsyncSessionLocal() as session:
        if source_id:
            source_obj = await session.scalar(
                select(Source).where(Source.id == source_id, Source.is_deleted.is_(False))
            )
            new_list = list(source_obj.cleanup_list)
            pattern = new_list.pop(cleanup_id)
            source_obj.cleanup_list = new_list
            session.add(source_obj)
        else:
            gs = await session.get(GlobalSettings, "cleanup_list")
            new_list = list(gs.value)
            pattern = new_list.pop(cleanup_id)
            gs.value = new_list
            session.add(gs)
        await session.commit()

    return await get_cleanup_menu_success_text(
        source_id=source_id,
        pattern=pattern,
        action="удален",
    )
