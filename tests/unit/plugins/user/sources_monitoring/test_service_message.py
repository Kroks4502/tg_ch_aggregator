from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from telethon.types import MessageActionPinMessage, MessageService, PeerChannel

from plugins.user.sources_monitoring import service_message


@pytest.mark.parametrize("is_monitored", [True, False])
async def test_service_message_marks_only_active_sources_read(client, monkeypatch, is_monitored):
    chat_id = -1000000000042
    message = MessageService(
        id=7,
        peer_id=PeerChannel(42),
        date=datetime.now(UTC),
        action=MessageActionPinMessage(),
    )
    monkeypatch.setattr(
        service_message,
        "_get_active_source_ids",
        AsyncMock(return_value={chat_id} if is_monitored else set()),
    )

    await service_message.on_service_message(client, message)

    if is_monitored:
        client.send_read_acknowledge.assert_awaited_once_with(chat_id, max_id=7)
    else:
        client.send_read_acknowledge.assert_not_called()
