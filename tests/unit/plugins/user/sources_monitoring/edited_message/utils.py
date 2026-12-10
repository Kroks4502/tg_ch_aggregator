from unittest.mock import AsyncMock, MagicMock, Mock

from pytest_mock import MockerFixture

from plugins.user.types import Operation

from ..utils import (
    default_log_asserts,
    set_return_value,
    setup_json_loads,
)

ALL = [
    "default_edited_message_log_asserts",
    "setup_filtered",
    "setup_get_history_obj",
    "setup_source",
    setup_json_loads,
]

_mock_session = None


def default_edited_message_log_asserts(caplog):
    default_log_asserts(caplog=caplog, operation=Operation.EDIT)


def setup_filtered(mocker: MockerFixture, return_value=...):
    mock = mocker.patch(
        "plugins.user.sources_monitoring.edited_message.get_filter_id_or_none"
    )
    set_return_value(mock, return_value)
    return mock


def setup_get_history_obj(mocker: MockerFixture, return_value=...):
    """Мокает AsyncSessionLocal, возвращает mock-сессию.
    session.scalar.return_value — история, session.add — запись сохранения."""
    global _mock_session

    history_mock = MagicMock() if return_value is ... else return_value

    _mock_session = AsyncMock()
    _mock_session.scalar = AsyncMock(return_value=history_mock)
    _mock_session.get = AsyncMock(return_value=MagicMock())
    _mock_session.add = Mock()
    _mock_session.commit = AsyncMock()

    mock_ctx = MagicMock()
    mock_ctx.__aenter__ = AsyncMock(return_value=_mock_session)
    mock_ctx.__aexit__ = AsyncMock(return_value=False)

    mocker.patch(
        "plugins.user.sources_monitoring.edited_message.AsyncSessionLocal",
        return_value=mock_ctx,
    )
    return _mock_session


def setup_source(mocker: MockerFixture, return_value=...):
    # _mock_session должна быть уже создана setup_get_history_obj
    mock_source = MagicMock() if return_value is ... else return_value
    if _mock_session is not None:
        _mock_session.get.return_value = mock_source
    return mock_source
