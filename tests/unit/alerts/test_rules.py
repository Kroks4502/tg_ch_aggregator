from unittest.mock import AsyncMock, Mock

import pytest

from alerts.rules import RuleSchedulingError, create_counter_rule, delete_rule
from models import AlertRule


@pytest.fixture
def session(mocker):
    context = mocker.patch("alerts.rules.AsyncSessionLocal").return_value
    session = context.__aenter__.return_value
    session.add = Mock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_create_does_not_commit_if_scheduling_fails(session):
    schedule = Mock(side_effect=RuntimeError("scheduler unavailable"))
    unschedule = Mock()

    with pytest.raises(RuleSchedulingError):
        await create_counter_rule(user_id=1, category_id=None, config={}, schedule=schedule, unschedule=unschedule)

    session.commit.assert_not_awaited()
    unschedule.assert_called_once_with(session.add.call_args.args[0])


@pytest.mark.asyncio
async def test_delete_succeeds_if_scheduled_job_cleanup_fails(session):
    rule = AlertRule(id=1, type="counter")
    session.get = AsyncMock(return_value=rule)
    session.delete = AsyncMock()
    unschedule = Mock(side_effect=RuntimeError("scheduler unavailable"))

    assert await delete_rule(1, unschedule=unschedule) is rule

    session.commit.assert_awaited_once()
    unschedule.assert_called_once_with(rule)
