import logging

from telethon import utils

from plugins.user.sources_monitoring.common import _get_active_source_ids

log = logging.getLogger(__name__)


async def on_service_message(client, message) -> None:
    """Пометить сервисное сообщение в активном источнике прочитанным."""
    chat_id = utils.get_peer_id(message.peer_id)
    if chat_id not in await _get_active_source_ids():
        return
    try:
        await client.send_read_acknowledge(chat_id, max_id=message.id)
    except Exception:
        log.exception("Не удалось отметить сервисное сообщение %s в чате %s прочитанным", message.id, chat_id)
