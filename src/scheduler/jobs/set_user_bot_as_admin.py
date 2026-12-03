import logging

from clients import telethon_user_client
from db import AsyncSessionLocal
from models import User
from settings import USER_BOT_NAME

logger = logging.getLogger(__name__)


async def set_user_bot_as_admin_job():
    """Установить userbot как администратора в таблице User."""
    logger.debug("Starting job...")
    me = await telethon_user_client.get_me()
    user_id = me.id

    async with AsyncSessionLocal() as session:
        user_obj = await session.get(User, user_id)
        if user_obj:
            if not user_obj.is_admin:
                user_obj.is_admin = True
                session.add(user_obj)
                await session.commit()
                logger.info("UserBot %s set as admin", user_id)
            else:
                logger.info("UserBot %s is already admin", user_id)
        else:
            session.add(User(id=user_id, username=USER_BOT_NAME, is_admin=True))
            await session.commit()
            logger.info("UserBot %s created and set as admin", user_id)

    import clients

    clients.userbot_me_id = user_id

    logger.debug("Job completed")
