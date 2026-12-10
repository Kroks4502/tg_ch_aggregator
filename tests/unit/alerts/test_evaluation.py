from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from alerts import counter_rule, regex_rule
from common.dto import AlertNotification
from models import AlertRule


@pytest.fixture
def alert_session(mocker):
    def configure(module):
        context = mocker.patch.object(module, "AsyncSessionLocal").return_value
        db = context.__aenter__.return_value
        db.add = Mock()
        notifier = SimpleNamespace(alert=AsyncMock())
        mocker.patch.object(module, "get_alert_notifier", return_value=notifier)

        async def refresh(history):
            db.commit.assert_awaited_once()
            history.id = 42

        db.refresh.side_effect = refresh
        return db, notifier

    return configure


async def test_regex_alert_uses_snapshot_and_persists_match_before_notifying(alert_session):
    db, notifier = alert_session(regex_rule)
    db.scalars = AsyncMock(
        return_value=Mock(
            all=Mock(
                return_value=[
                    AlertRule(id=8, user_id=19, type="regex", config={"regex": "alert"}),
                    AlertRule(id=9, user_id=20, type="regex", config={"regex": "unmatched"}),
                ]
            )
        )
    )
    snapshot = {"id": 5, "text": "an ALERT arrived"}

    await regex_rule.check_message_by_regex_alert_rule(-100, snapshot)

    db.add.assert_called_once()
    history = db.add.call_args.args[0]
    assert history.alert_rule_id == 8
    assert history.category_id == -100
    assert history.data.message == snapshot
    assert (history.data.match.start, history.data.match.end, history.data.match.text) == (3, 8, "ALERT")
    notifier.alert.assert_awaited_once_with(AlertNotification(alert_id=42, user_id=19))


async def test_regex_alert_ignores_messages_without_text(mocker):
    session_factory = mocker.patch.object(regex_rule, "AsyncSessionLocal")
    await regex_rule.check_message_by_regex_alert_rule(-100, {"id": 5, "text": None})
    session_factory.assert_not_called()


@pytest.mark.parametrize("amount, fires", [(2, False), (3, False), (4, True)])
async def test_counter_alert_fires_only_above_threshold(alert_session, amount, fires):
    db, notifier = alert_session(counter_rule)
    db.scalar = AsyncMock(return_value=amount)
    rule = AlertRule(
        id=8,
        user_id=19,
        category_id=-100,
        type="counter",
        config={"threshold": 3, "job_interval": 5, "count_interval": 10},
    )

    await counter_rule.evaluation_counter_rule_job(rule)

    assert db.scalar.await_args.args[1] == {"category_id": -100, "count_interval": 10}
    if fires:
        assert db.add.call_args.args[0].data.actual_amount_messages == amount
        notifier.alert.assert_awaited_once_with(AlertNotification(alert_id=42, user_id=19))
    else:
        db.add.assert_not_called()
        notifier.alert.assert_not_awaited()
