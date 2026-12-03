from sqlalchemy import select

from db import AsyncSessionLocal
from models import GlobalSettings, Source
from plugins.bot import router
from plugins.bot.handlers.cleanup.common.utils import get_cleanup_menu_text
from plugins.bot.menu import Menu


@router.page(path=r"/cl/", pagination=True)
async def list_cleanup(menu: Menu):
    source_id = menu.path.get_value("s")

    async with AsyncSessionLocal() as session:
        if source_id and await menu.is_admin_user():
            source_obj = await session.scalar(
                select(Source).where(Source.id == source_id, Source.is_deleted.is_(False))
            )
            cleanup_list = source_obj.cleanup_list
        else:
            gs = await session.get(GlobalSettings, "cleanup_list")
            cleanup_list = gs.value if gs else []

    menu.add_button.add()

    pagination = menu.set_pagination(total_items=len(cleanup_list))
    for idx, reg in enumerate(
        cleanup_list[pagination.offset : pagination.offset_with_size],
        pagination.offset,
    ):
        menu.add_row_button(reg, str(idx))

    return await get_cleanup_menu_text(source_id=source_id)
