from aiogram.types import Message, MessageOriginChannel
from sqlalchemy import and_, or_, select

from common.db_json_fields import PENDING_PUBLICATION
from common.links import get_message_link
from db import AsyncSessionLocal
from models import MessageHistory, TelegramOutbox
from plugins.bot import router
from plugins.bot.constants.text import DIALOG
from plugins.bot.menu import Menu


@router.wait_input(delete_previous_menu=False)
async def check_post_waiting_input(message: Message, menu: Menu) -> str:
    origin = message.forward_origin
    if not isinstance(origin, MessageOriginChannel):
        raise ValueError("❌ Перешли пост из канала с указанием автора.")

    chat_id, message_id = origin.chat.id, origin.message_id
    direct = and_(MessageHistory.source_id == chat_id, MessageHistory.source_message_id == message_id)
    forwarded = and_(
        MessageHistory.source_forward_from_chat_id == chat_id,
        MessageHistory.source_forward_from_message_id == message_id,
    )
    async with AsyncSessionLocal() as session:
        history = await session.scalar(
            select(MessageHistory)
            .where(or_(direct, forwarded))
            .order_by(direct.desc(), MessageHistory.repeat_history_id.is_(None).desc(), MessageHistory.id.desc())
            .limit(1)
        )

        needs_reconciliation = False
        if history is None:
            queued = (
                select(TelegramOutbox.id)
                .where(
                    TelegramOutbox.kind == "new",
                    TelegramOutbox.status.in_(("sending", "reconcile")),
                    or_(
                        and_(TelegramOutbox.source_id == chat_id, TelegramOutbox.message_id == message_id),
                        and_(
                            TelegramOutbox.original_source_id == chat_id,
                            TelegramOutbox.original_message_id == message_id,
                        ),
                    ),
                )
                .exists()
            )
            needs_reconciliation = await session.scalar(select(queued))

    post = f"[Пост]({get_message_link(chat_id, message_id)})"
    if needs_reconciliation:
        return f"⚠ Публикация {post} требует сверки."
    if history is None:
        return f"❌ {post} отсутствует в истории."
    if history.deleted_at is not None:
        return f"🗑 {post} удалён в источнике."
    if history.filter_id is not None:
        menu.add_row_button("Перейти к фильтру", f"/f/{history.filter_id}/")
        return f"⚠ {post} был отфильтрован."
    if history.category_message_id is not None:
        destination = get_message_link(history.category_id, history.category_message_id)
        return f"✅ {post} был опубликован. [Открыть публикацию]({destination})"
    if history.repeat_history_id is not None:
        return f"ℹ️ {post} отмечен как повтор."
    if history.data.get(PENDING_PUBLICATION):
        return f"⚠ Публикация {post} требует сверки."
    return f"⚠ {post} есть в истории, публикация не сохранена."


@router.page(path=r"^/o/:check_post/", reply=True, add_wait_for_input=check_post_waiting_input)
async def check_post() -> str:
    return DIALOG.format(doing="проверяешь пост в истории.", action="Перешли пост из канала в этот чат")
