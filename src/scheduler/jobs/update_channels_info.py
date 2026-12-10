import logging

from sqlalchemy import select
from telethon.errors import ChannelPrivateError

from common.dto import AdminNotification, Button, ButtonRow
from common.menu_paths import CATEGORY_DETAIL_PATH, SOURCE_DETAIL_PATH
from common.notifier_registry import get_admin_notifier
from db import AsyncSessionLocal
from models import Category, Source
from settings import USER_BOT_NAME

logger = logging.getLogger(__name__)

GO_TO_CATEGORY = "Перейти к категории"
GO_TO_SOURCE = "Перейти к источнику"

ERROR_NOT_FOUND_CHANNEL = f"{{channel_title}} ({{channel_id}}) отсутствует в диалогах {USER_BOT_NAME}"
ERROR_NOT_FOUND_CATEGORY = f"Категория {ERROR_NOT_FOUND_CHANNEL}"
ERROR_NOT_FOUND_SOURCE = f"Источник {ERROR_NOT_FOUND_CHANNEL}"


async def update_channels_info_job(telethon_user_client):
    logger.debug("Starting job...")

    user_client_chats = {dialog.id: dialog.entity async for dialog in telethon_user_client.iter_dialogs()}

    async with AsyncSessionLocal() as session:
        sources = (await session.scalars(select(Source).where(Source.is_deleted.is_(False)))).all()
        categories = (await session.scalars(select(Category))).all()

    for db_obj in (*sources, *categories):
        logger.debug("Updating info about %s...", db_obj.id)
        tg_entity = user_client_chats.get(db_obj.id)

        if not tg_entity:
            try:
                tg_entity = await telethon_user_client.get_entity(db_obj.id)
            except ChannelPrivateError as e:
                logger.warning("Could not get information for channel %s: %s", db_obj.id, e)
                tg_entity = None
            except Exception as e:
                logger.warning("get_entity(%s): %s", db_obj.id, e)
                tg_entity = None

        if not tg_entity:
            await send_not_found_chat_message_to_admins(db_obj)
            continue

        title = getattr(tg_entity, "title", None)
        if title and title != db_obj.title:
            async with AsyncSessionLocal() as session:
                model_cls = type(db_obj)
                obj = await session.get(model_cls, db_obj.id)
                if obj:
                    obj.title = title
                    session.add(obj)
                    await session.commit()
            logger.info("Title for %s updated to %r", db_obj.id, title)

    logger.debug("Job completed")


async def send_not_found_chat_message_to_admins(db_obj: Source | Category):
    logger.debug("Sending message to admins about not found chat %s...", db_obj.id)
    if isinstance(db_obj, Source):
        text = ERROR_NOT_FOUND_SOURCE.format(channel_title=db_obj.title, channel_id=db_obj.id)
        button_text = GO_TO_SOURCE
        callback_data = SOURCE_DETAIL_PATH.format(source_id=db_obj.id) + "?new"
    else:
        text = ERROR_NOT_FOUND_CATEGORY.format(channel_title=db_obj.title, channel_id=db_obj.id)
        button_text = GO_TO_CATEGORY
        callback_data = CATEGORY_DETAIL_PATH.format(category_id=db_obj.id) + "?new"

    logger.warning("Channel %s (%s) is missing from %s dialogs", db_obj.title, db_obj.id, USER_BOT_NAME)
    await get_admin_notifier().notify(
        AdminNotification(
            text=text,
            button_rows=(ButtonRow(buttons=(Button(text=button_text, callback_data=callback_data),)),),
        )
    )
    logger.info("Message to admins about not found chat %s sent", db_obj.id)
