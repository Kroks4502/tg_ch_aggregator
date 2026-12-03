from sqlalchemy import select

from db import AsyncSessionLocal
from models import GlobalSettings, Source
from plugins.bot import router
from plugins.bot.handlers.cleanup.common.utils import get_cleanup_menu_text
from plugins.bot.menu import Menu


@router.page(path=r"/cl/\d+/")
async def detail_cleanup_regex(menu: Menu):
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

    if await menu.is_admin_user():
        menu.add_button.edit()
        menu.add_button.delete()

    return await get_cleanup_menu_text(
        source_id=source_id,
        pattern=pattern,
    )
