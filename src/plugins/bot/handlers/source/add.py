import logging
import re

from aiogram.types import Message, MessageOriginChannel
from sqlalchemy.dialects.postgresql import insert
from telethon import errors as telethon_errors
from telethon import utils as tl_utils
from telethon.errors import UserAlreadyParticipantError
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.tl.functions.messages import CheckChatInviteRequest, ImportChatInviteRequest
from telethon.tl.types import ChatInvite, ChatInviteAlready, ChatInvitePeek

from clients import get_user_client
from db import AsyncSessionLocal
from models import Source
from plugins.bot import router, validators
from plugins.bot.constants.text import ERROR_NOT_CHANNEL, ERROR_UNKNOWN
from plugins.bot.handlers.source.common.constants import (
    ACTION_ENTER_SOURCE_LINK,
    ERROR_EXISTED_SOURCE,
    ERROR_JOIN_CHAT_FAILED,
)
from plugins.bot.handlers.source.common.utils import (
    get_dialog_text,
    get_source_menu_success_text,
)
from plugins.bot.menu import Menu
from plugins.bot.utils.chat_info import get_chat_info
from plugins.bot.utils.links import get_channel_formatted_link
from plugins.user.sources_monitoring.common import invalidate_active_source_cache


@router.wait_input(initial_text="⏳ Проверка…", send_to_admins=True)
async def add_source_waiting_input(
    message: Message,
    menu: Menu,
):
    entity, invite_hash = await _get_channel_entity(message)
    entity = await _join_to_chat(entity, invite_hash)
    validators.is_channel(entity)

    category_id = menu.path.get_value("c")
    source_obj = await _create_source(entity, category_id)
    invalidate_active_source_cache()

    cat_link = await get_channel_formatted_link(category_id)
    chat_info = await get_chat_info(source_obj)
    return await get_source_menu_success_text(
        source_id=source_obj.id,
        action=f"добавлен в категорию **{cat_link}**\n\n{chat_info}",
    )


@router.page(
    path=r"/c/-\d+/s/:add/",
    reply=True,
    add_wait_for_input=add_source_waiting_input,
)
async def add_source(menu: Menu):
    return await get_dialog_text(
        category_id=menu.path.get_value("c"),
        doing="добавляешь",
        action=ACTION_ENTER_SOURCE_LINK,
    )


async def _get_channel_entity(message: Message):
    origin = message.forward_origin
    if isinstance(origin, MessageOriginChannel):
        try:
            entity = await get_user_client().get_entity(origin.chat.username or origin.chat.id)
        except (ValueError, telethon_errors.ChannelPrivateError) as error:
            raise ValueError("❌ Пользовательскому клиенту недоступен канал. Отправь ссылку-приглашение.") from error
        return entity, None
    if origin is not None:
        raise ValueError(ERROR_NOT_CHANNEL)

    validators.is_text(message)
    try:
        source_link = message.text.strip(" /\n")
        invite = re.fullmatch(r"https://t\.me/(?:\+|joinchat/)([^/\s]+)", source_link)
        if invite:
            invite_hash = invite[1]
            invite_info = await get_user_client()(CheckChatInviteRequest(hash=invite_hash))
            return invite_info, invite_hash

        username = re.sub(r"(https://)|((\.|)t\.me(/|))", "", source_link)
        lookup = int(username) if re.fullmatch(r"-?\d+", username) else username
        entity = await get_user_client().get_entity(lookup)
        return entity, None

    except Exception as e:
        logging.error(e, exc_info=True)
        raise ValueError(f"{ERROR_UNKNOWN}\n\n{e}")


async def _join_to_chat(entity, invite_hash: str | None):
    if isinstance(entity, ChatInvite):
        if not entity.broadcast or entity.megagroup:
            raise ValueError(ERROR_NOT_CHANNEL)
    elif isinstance(entity, (ChatInviteAlready, ChatInvitePeek)):
        validators.is_channel(entity.chat)
        if isinstance(entity, ChatInviteAlready):
            return entity.chat
    else:
        validators.is_channel(entity)

    client = get_user_client()
    try:
        if invite_hash is not None:
            try:
                result = await client(ImportChatInviteRequest(hash=invite_hash))
            except UserAlreadyParticipantError:
                current_invite = await client(CheckChatInviteRequest(hash=invite_hash))
                if isinstance(current_invite, ChatInviteAlready):
                    return current_invite.chat
                raise
            return result.chats[0]

        try:
            await client(JoinChannelRequest(entity))
        except UserAlreadyParticipantError:
            pass
        return entity
    except Exception as e:
        logging.error(e, exc_info=True)
        raise ValueError(f"{ERROR_JOIN_CHAT_FAILED}\n\n{e}")


async def _create_source(entity, category_id: int) -> Source:
    channel_id = tl_utils.get_peer_id(entity)
    title = getattr(entity, "title", str(channel_id))
    statement = (
        insert(Source)
        .values(id=channel_id, title=title, category_id=category_id)
        .on_conflict_do_update(
            index_elements=[Source.id],
            set_={"title": title, "category_id": category_id, "is_deleted": False},
            where=Source.is_deleted.is_(True),
        )
        .returning(Source)
    )
    async with AsyncSessionLocal() as session:
        source_obj = await session.scalar(statement)
        if source_obj is None:
            raise ValueError(ERROR_EXISTED_SOURCE)
        await session.commit()
        return source_obj
