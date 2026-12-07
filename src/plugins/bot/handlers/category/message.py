from aiogram import Bot
from sqlalchemy import select

from db import AsyncSessionLocal
from models import MessageHistory
from plugins.bot import router
from plugins.bot.menu import Menu

MESSAGE_NOT_EXISTS = "Сообщение было удалено источником"

GET_CATEGORY_MESSAGE_BUTTON_TEXT = "Сообщение категории"
GET_CATEGORY_MESSAGE_PATH = "/c/{category_id}/m/{message_id}/"


@router.page(path=GET_CATEGORY_MESSAGE_PATH.format(category_id=r"-\d+", message_id=r"\d+"))
async def get_category_message(
    bot: Bot,
    menu: Menu,
):
    category_id = menu.path.get_value("c")
    category_message_id = menu.path.get_value("m")

    async with AsyncSessionLocal() as session:
        history_obj = await session.scalar(
            select(MessageHistory).where(
                MessageHistory.category_id == category_id,
                MessageHistory.category_message_id == category_message_id,
            )
        )

    if not history_obj:
        await bot.send_message(
            chat_id=menu.user.id,
            text=MESSAGE_NOT_EXISTS,
        )
        return

    if history_obj.category_media_group_id:
        async with AsyncSessionLocal() as session:
            message_ids = (
                await session.scalars(
                    select(MessageHistory.category_message_id)
                    .where(
                        MessageHistory.category_id == category_id,
                        MessageHistory.category_media_group_id == history_obj.category_media_group_id,
                        MessageHistory.category_message_id.is_not(None),
                    )
                    .order_by(MessageHistory.category_message_id)
                )
            ).all()
    else:
        message_ids = [category_message_id]

    await bot.forward_messages(
        chat_id=menu.user.id,
        from_chat_id=category_id,
        message_ids=message_ids,
    )
