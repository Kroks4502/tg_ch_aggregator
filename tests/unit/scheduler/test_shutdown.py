import asyncio
import importlib

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from scheduler import run


async def test_scheduler_shutdown_awaits_job_cleanup(mocker):
    scheduler_module = importlib.import_module("scheduler")
    scheduler = AsyncIOScheduler()
    mocker.patch.object(scheduler_module, "scheduler", scheduler)
    mocker.patch.object(run, "scheduler", scheduler)
    started = asyncio.Event()
    finished = asyncio.Event()

    async def job():
        started.set()
        try:
            await asyncio.Future()
        finally:
            await asyncio.sleep(0)
            finished.set()

    await run.stop_scheduler()
    scheduled = scheduler_module.add_job(job, id="startup_cleanup")
    assert scheduled.name == "startup_cleanup"
    scheduler.start()
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
    finally:
        await asyncio.wait_for(run.stop_scheduler(), timeout=1)

    assert finished.is_set()
    assert not scheduler.running


async def test_scheduler_initializes_user_before_connecting_jobs(mocker):
    from unittest.mock import Mock

    scheduler = mocker.patch.object(run, "scheduler")
    register_user = mocker.patch.object(run, "set_user_bot_as_admin_job", return_value=42)
    sync_rules = mocker.patch.object(run, "add_all_evaluation_counter_rule_job")
    add_job = mocker.patch.object(run, "add_job")
    bot, client = Mock(), Mock()

    def require_initialized(*_args, **_kwargs):
        register_user.assert_awaited_once_with(client)
        sync_rules.assert_awaited_once()

    add_job.side_effect = require_initialized
    await run.run_scheduler(client, bot)

    jobs = {call.kwargs["id"]: call for call in add_job.call_args_list}
    assert len(jobs) == 9
    assert jobs["cleanup_delivery_queue"].kwargs["minutes"] == 10
    for name, args, interval in [
        ("processing_unread_messages_job", [client], 5),
        ("update_users_info_job", [bot, 42], 180),
        ("update_channels_info_job", [client], 180),
    ]:
        assert jobs[name + "_startup"].kwargs["args"] == args
        assert jobs[name].kwargs["args"] == args
        assert jobs[name].kwargs["minutes"] == interval
    assert jobs["sync_counter_rules"].args[0] is sync_rules
    assert jobs["cleanup_message_history_job"].args[0] is run.cleanup_message_history_job
    scheduler.start.assert_called_once_with()
