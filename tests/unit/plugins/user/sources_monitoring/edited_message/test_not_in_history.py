import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from _pytest.logging import LogCaptureFixture
from pytest_mock import MockerFixture

from plugins.user.sources_monitoring import edited_message

from .utils import (
    default_edited_message_log_asserts,
    setup_get_history_obj,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("with_telegram_dates", [False, True])
async def test_not_in_history_message(
    mocker: MockerFixture,
    caplog: LogCaptureFixture,
    client: Mock,
    message: Mock,
    with_telegram_dates: bool,
):
    caplog.set_level(logging.DEBUG)

    setup_get_history_obj(mocker, return_value=None)

    message.date = datetime.now(UTC) - timedelta(days=1) if with_telegram_dates else None
    message.edit_date = message.date + timedelta(minutes=1) if with_telegram_dates else None
    await edited_message.edited_message(client=client, message=message)

    assert "MessageUnknownError" not in caplog.text
    assert "Source 0 edited message 0, message is missing from history" in caplog.text
    default_edited_message_log_asserts(caplog=caplog)
