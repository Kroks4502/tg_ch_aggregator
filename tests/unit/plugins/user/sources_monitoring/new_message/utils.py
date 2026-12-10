from unittest.mock import AsyncMock, MagicMock, Mock

from pytest_mock import MockerFixture

from models import MessageHistory
from plugins.user.types import Operation

from ..utils import (
    default_log_asserts,
    set_return_value,
    setup_json_loads,
)

ALL = [
    "default_new_message_log_asserts",
    "setup_repeated",
    "setup_filtered",
    "setup_source",
    "setup_history_save",
    "history_new_message_asserts",
    "history_with_category_asserts",
    setup_json_loads,
]

_mock_session = None


def default_new_message_log_asserts(caplog, block_id: int = 0) -> None:
    default_log_asserts(caplog=caplog, operation=Operation.NEW, block_id=block_id)


def setup_repeated(mocker: MockerFixture, return_value=...) -> MagicMock:
    mock = mocker.patch("plugins.user.sources_monitoring.new_message.get_repeated_history_id_or_none")
    set_return_value(mock, return_value)
    return mock


def setup_filtered(mocker: MockerFixture, return_value=...) -> MagicMock:
    mock = mocker.patch("plugins.user.sources_monitoring.new_message.get_filter_id_or_none")
    set_return_value(mock, return_value)
    return mock


def setup_source(mocker: MockerFixture, return_value=...) -> MagicMock:
    global _mock_session
    mock_source = MagicMock() if return_value is ... else return_value

    _mock_session = AsyncMock()
    _mock_session.get = AsyncMock(return_value=mock_source)
    _mock_session.add = Mock()
    _mock_session.commit = AsyncMock()
    _mock_session.scalar = AsyncMock(return_value=None)

    mock_ctx = MagicMock()
    mock_ctx.__aenter__ = AsyncMock(return_value=_mock_session)
    mock_ctx.__aexit__ = AsyncMock(return_value=False)

    mocker.patch(
        "plugins.user.sources_monitoring.new_message.AsyncSessionLocal",
        return_value=mock_ctx,
    )
    return mock_source


def setup_history_save(mocker: MockerFixture) -> Mock:
    # _mock_session должен быть уже создан в setup_source
    return _mock_session.add


def setup_check_regex_alert(mocker: MockerFixture) -> MagicMock:
    """Мок для check_message_by_regex_alert_rule (Telethon-версия вызывает после отправки)."""
    return mocker.patch(
        "plugins.user.sources_monitoring.new_message.check_message_by_regex_alert_rule",
    )


def history_new_message_asserts(
    history: MessageHistory,
    input_source: MagicMock,
    input_message: Mock,
    repeat_history_id: int = None,
    filter_id: int = None,
) -> None:
    assert history.source_id is input_source.id
    assert history.source_media_group_id == (
        str(input_message.grouped_id) if input_message.grouped_id is not None else None
    )
    assert history.source_message_id is input_message.id

    # Telethon: forward origin через get_fwd_origin() — None если message.fwd_from is None
    assert history.source_forward_from_chat_id is None
    assert history.source_forward_from_message_id is None

    assert history.category_id is input_source.category_id
    assert history.repeat_history_id is repeat_history_id
    assert history.filter_id is filter_id
    assert history.created_at is input_message.date

    assert "first_message" in history.data
    assert "source" in history.data["first_message"]


def history_with_category_asserts(
    history: MessageHistory,
    input_source: MagicMock,
    mock_category_msg: MagicMock,
) -> None:
    assert history.category_message_rewritten is input_source.is_rewrite
    assert history.category_message_id is mock_category_msg.id
    # Telethon: grouped_id (был media_group_id)
    assert history.category_media_group_id == (
        str(mock_category_msg.grouped_id) if mock_category_msg.grouped_id is not None else None
    )

    assert "category" in history.data["first_message"]
