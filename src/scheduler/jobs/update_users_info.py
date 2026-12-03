import logging

from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select

from clients import aiogram_bot
from db import AsyncSessionLocal
from models import User

logger = logging.getLogger(__name__)


async def update_users_info_job():
    """Обновить информацию о пользователях бота."""
    logger.debug("Starting job...")

    from clients import userbot_me_id

    async with AsyncSessionLocal() as session:
        users = (await session.scalars(select(User).where(User.id != userbot_me_id))).all()

    for db_user in users:
        logger.debug("Updating info about user %s...", db_user.id)
        try:
            tg_chat = await aiogram_bot.get_chat(db_user.id)
            if tg_chat.username and db_user.username != tg_chat.username:
                async with AsyncSessionLocal() as session:
                    obj = await session.get(User, db_user.id)
                    if obj:
                        obj.username = tg_chat.username
                        session.add(obj)
                        await session.commit()
                logger.info("Username for user %s updated", db_user.id)
        except TelegramAPIError as e:
            logger.error("При обновлении информации о пользователях произошла ошибка: %s", e, exc_info=True)

    logger.debug("Job completed")
