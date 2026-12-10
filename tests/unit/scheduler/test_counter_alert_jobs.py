import importlib

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from models import AlertRule
from scheduler.jobs import alerts


async def test_startup_registers_existing_counter_alert(mocker):
    scheduler = AsyncIOScheduler()
    mocker.patch.object(importlib.import_module("scheduler"), "scheduler", scheduler)
    mocker.patch.object(alerts, "scheduler", scheduler)

    rule = AlertRule(id=42, type="counter", config={"job_interval": 5, "count_interval": 10, "threshold": 3})
    session = mocker.patch.object(alerts, "AsyncSessionLocal").return_value.__aenter__.return_value
    session.scalars = mocker.AsyncMock(return_value=mocker.Mock(all=mocker.Mock(return_value=[rule])))
    session.get = mocker.AsyncMock(return_value=rule)
    evaluate = mocker.patch.object(alerts, "evaluation_counter_rule_job")

    await alerts.add_all_evaluation_counter_rule_job()
    await alerts.add_all_evaluation_counter_rule_job()

    (job,) = scheduler.get_jobs()
    assert job.id == "counter_alert_rule_42"
    assert job.trigger.interval.total_seconds() == 300
    await job.func()
    session.get.assert_awaited_once_with(AlertRule, 42)
    evaluate.assert_awaited_once_with(rule)
