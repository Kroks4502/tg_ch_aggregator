from sqlalchemy import func, select

from db import AsyncSessionLocal
from filter_types import FilterType
from models import Filter
from plugins.bot import router
from plugins.bot.handlers.filter.common.constants import (
    PLURAL_COMMON_FILTER_TITLE,
    PLURAL_FILTER_TITLE,
)
from plugins.bot.handlers.filter.common.utils import get_filter_menu_text
from plugins.bot.menu import Menu
from utils.menu import ButtonData


@router.page(path=r"/ft/")
async def list_types_filters(menu: Menu):
    source_id = menu.path.get_value("s")

    menu.add_button.filters_histories()

    async with AsyncSessionLocal() as session:
        base = select(Filter.type, func.count(Filter.id).label("count")).group_by(Filter.type)
        if source_id:
            base = base.where(Filter.source_id == source_id)
        else:
            base = base.where(Filter.source_id.is_(None))

        rows = (await session.execute(base)).all()

    amounts = {r.type: r.count for r in rows}
    menu.add_rows_from_data(
        data=[ButtonData(ft.name, ft.value, amounts.get(ft.value, 0)) for ft in FilterType],
        postfix="f/",
    )

    return await get_filter_menu_text(
        title=PLURAL_FILTER_TITLE,
        title_common=PLURAL_COMMON_FILTER_TITLE,
        source_id=source_id,
    )
