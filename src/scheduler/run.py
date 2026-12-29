import asyncio

from apscheduler.events import EVENT_SCHEDULER_SHUTDOWN
from apscheduler.triggers.cron import CronTrigger

from plugins.user.delivery.queue import cleanup_delivery_queue
from scheduler import add_job, scheduler, wait_for_active_jobs
from scheduler.jobs.alerts import add_all_evaluation_counter_rule_job
from scheduler.jobs.cleanup_message_history import cleanup_message_history_job
from scheduler.jobs.processing_unread_messages import processing_unread_messages_job
from scheduler.jobs.set_user_bot_as_admin import set_user_bot_as_admin_job
from scheduler.jobs.update_channels_info import update_channels_info_job
from scheduler.jobs.update_users_info import update_users_info_job


async def run_scheduler(user_client, bot):
    user_id = await set_user_bot_as_admin_job(user_client)
    await add_all_evaluation_counter_rule_job()

    for job, args, minutes in (
        (processing_unread_messages_job, [user_client], 5),
        (update_users_info_job, [bot, user_id], 180),
        (update_channels_info_job, [user_client], 180),
    ):
        add_job(job, args=args, id=job.__name__ + "_startup")
        add_job(job, "interval", args=args, minutes=minutes, id=job.__name__, max_instances=1)

    add_job(add_all_evaluation_counter_rule_job, "interval", minutes=5, id="sync_counter_rules")
    add_job(
        cleanup_message_history_job,
        CronTrigger(hour=0, minute=0),
        id=cleanup_message_history_job.__name__,
        max_instances=1,
    )
    add_job(cleanup_delivery_queue, "interval", minutes=10, id="cleanup_delivery_queue", max_instances=1)
    scheduler.start()


async def stop_scheduler():
    if not scheduler.running:
        return

    stopped = asyncio.Event()

    def mark_stopped(_event):
        stopped.set()

    scheduler.add_listener(mark_stopped, EVENT_SCHEDULER_SHUTDOWN)
    try:
        scheduler.shutdown()
        await stopped.wait()
        await wait_for_active_jobs()
    finally:
        scheduler.remove_listener(mark_stopped)
