from plugins.bot import router
from plugins.bot.buttons import CHECK_POST_BTN
from plugins.bot.menu import Menu


@router.page(path=r"/o/")
async def options(menu: Menu):
    menu.add_row_button("Пользователи", "u")
    menu.add_row_button(CHECK_POST_BTN.get_processed_title(), CHECK_POST_BTN.path)

    return "**Параметры**"
