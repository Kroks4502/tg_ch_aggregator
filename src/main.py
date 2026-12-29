import asyncio
import logging
import pkgutil
import signal
from contextlib import AsyncExitStack, suppress

from aiogram import Dispatcher

from clients import create_bot, create_user_client
from common.notifier_registry import (
    set_admin_notifier,
    set_alert_notifier,
    set_user_error_notifier,
)
from db import get_engine
from plugins.bot.fsm_storage import create_fsm_storage
from plugins.user.delivery.worker import run_delivery_worker
from scheduler.run import run_scheduler, stop_scheduler
from settings import IS_ONLY_BOT, check_required_env_vars, configure_logging

logger = logging.getLogger(__name__)


def main():
    configure_logging()
    check_required_env_vars()
    asyncio.run(startup())


async def startup():
    stop_requested = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop_requested.set)

    try:
        async with AsyncExitStack() as resources:
            resources.push_async_callback(get_engine().dispose)

            bot = create_bot()
            resources.push_async_callback(bot.session.close)

            client = create_user_client()
            resources.push_async_callback(client.disconnect)

            resources.push_async_callback(stop_scheduler)

            storage = await create_fsm_storage()
            resources.push_async_callback(storage.close)
            dispatcher = Dispatcher(storage=storage)
            _load_bot_handlers(dispatcher)
            register_notifiers(bot)
            logger.info("Starting application...")
            await _run_workers(dispatcher, bot, client, stop_requested)
    finally:
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)


async def _run_workers(dispatcher, bot, client, stop_requested):
    stop = asyncio.create_task(stop_requested.wait())
    polling = asyncio.create_task(
        dispatcher.start_polling(bot, handle_signals=False, close_bot_session=False, tasks_shutdown_timeout=1)
    )
    workers = {polling}
    if not IS_ONLY_BOT:
        workers.add(asyncio.create_task(_run_userbot(client, bot)))

    try:
        done, _ = await asyncio.wait(workers | {stop}, return_when=asyncio.FIRST_COMPLETED)
        for task in done & workers:
            task.result()
        if stop not in done:
            raise RuntimeError("A Telegram worker stopped unexpectedly")
    finally:
        try:
            if not polling.done():
                with suppress(RuntimeError):
                    await dispatcher.stop_polling()
        finally:
            for task in workers | {stop}:
                task.cancel()
            await asyncio.gather(*workers, stop, return_exceptions=True)


async def _run_userbot(client, bot):
    _register_telethon_handlers(client)
    await client.connect()
    if not await client.is_user_authorized():
        raise RuntimeError("Telethon userbot is not authorized. Run python create_tg_sessions.py.")
    logger.info("Telethon userbot connected")
    await run_scheduler(client, bot)
    async with asyncio.TaskGroup() as tasks:
        sender = tasks.create_task(run_delivery_worker(client))
        await client.run_until_disconnected()
        sender.cancel()


def _register_telethon_handlers(client):
    from telethon import events, types, utils

    from plugins.user.delivery.queue import enqueue
    from plugins.user.sources_monitoring.common import _get_active_source_ids, is_monitored_filter

    async def on_new_update(event):
        if await is_monitored_filter(event):
            await enqueue(event.chat_id, "new", [event.message])

    async def on_edited_update(event):
        if await is_monitored_filter(event):
            await enqueue(event.chat_id, "edit", [event.message])

    async def on_deleted_update(event):
        if event.chat_id in await _get_active_source_ids():
            await enqueue(event.chat_id, "delete", deleted_ids=event.deleted_ids)

    async def on_service_update(update):
        if isinstance(update.message, types.MessageService):
            chat_id = utils.get_peer_id(update.message.peer_id)
            if chat_id in await _get_active_source_ids():
                await enqueue(chat_id, "service", [update.message])

    client.add_event_handler(on_new_update, events.NewMessage())
    client.add_event_handler(on_edited_update, events.MessageEdited())
    client.add_event_handler(on_deleted_update, events.MessageDeleted())
    client.add_event_handler(
        on_service_update,
        events.Raw(types=(types.UpdateNewMessage, types.UpdateNewChannelMessage)),
    )


def register_notifiers(bot):
    from plugins.bot.notifiers import AdminBotNotifier, AlertBotNotifier, UserErrorBotNotifier

    set_admin_notifier(AdminBotNotifier(bot))
    set_alert_notifier(AlertBotNotifier(bot))
    set_user_error_notifier(UserErrorBotNotifier(bot))


def _load_bot_handlers(dispatcher):
    import plugins.bot.handlers as h_pkg
    from plugins.bot import router

    for _, name, _ in pkgutil.walk_packages(h_pkg.__path__, h_pkg.__name__ + "."):
        __import__(name)
    dispatcher.include_router(router.root_router)


if __name__ == "__main__":
    main()
