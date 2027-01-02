import logging
from asyncio import sleep
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from time import monotonic
from typing import Any

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.methods import GetUpdates
from telethon import TelegramClient
from telethon.tl.functions import channels, messages

from settings import API_HASH, API_ID, BOT_TOKEN, IS_ONLY_BOT, SESSIONS_DIR, TELETHON_SESSION_PATH

_user_client: TelegramClient | None = None
userbot_me_id: int | None = None
logger = logging.getLogger(__name__)
defer_telegram_flood_wait: ContextVar[bool] = ContextVar("defer_telegram_flood_wait", default=False)
delivery_mutation: ContextVar[Callable[..., Awaitable[Any]] | None] = ContextVar("delivery_mutation", default=None)
_DELIVERY_REQUESTS = (
    messages.SendMessageRequest,
    messages.SendMediaRequest,
    messages.SendMultiMediaRequest,
    messages.ForwardMessagesRequest,
    messages.EditMessageRequest,
    messages.DeleteMessagesRequest,
    channels.DeleteMessagesRequest,
)


class UserTelegramClient(TelegramClient):
    @TelegramClient.flood_sleep_threshold.getter
    def flood_sleep_threshold(self):
        if defer_telegram_flood_wait.get():
            return 0
        return super().flood_sleep_threshold

    async def __call__(self, request, ordered=False, flood_sleep_threshold=None):
        call = super().__call__
        mutation = delivery_mutation.get()
        requests = request if isinstance(request, (list, tuple)) else (request,)
        if mutation is not None and any(isinstance(item, _DELIVERY_REQUESTS) for item in requests):
            return await mutation(call, request, ordered=ordered, flood_sleep_threshold=flood_sleep_threshold)
        return await call(request, ordered=ordered, flood_sleep_threshold=flood_sleep_threshold)


def create_bot() -> Bot:
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    bot.session.middleware(_log_polling_outages())
    return bot


def _log_polling_outages():
    started_at = None
    failures = 0
    retry_at = 0.0

    async def middleware(make_request, bot, method):
        nonlocal started_at, failures, retry_at
        if not isinstance(method, GetUpdates):
            return await make_request(bot, method)

        # Учитываем время, которое aiogram уже выждал перед повторной попыткой.
        delay = retry_at - monotonic()
        if delay > 0:
            await sleep(delay)

        try:
            result = await make_request(bot, method)
        except TelegramAPIError as error:
            now = monotonic()
            if isinstance(error, TelegramRetryAfter):
                retry_at = now + error.retry_after
            if started_at is None:
                started_at = now
                logger.warning("Telegram polling interrupted (bot_id=%s, error=%s)", bot.id, type(error).__name__)
            failures += 1
            raise

        if started_at is not None:
            logger.info(
                "Telegram polling recovered after %.1fs (bot_id=%s, failures=%s)",
                monotonic() - started_at,
                bot.id,
                failures,
            )
            started_at = None
            failures = 0
        return result

    return middleware


def create_user_client() -> TelegramClient:
    global _user_client
    if not IS_ONLY_BOT:
        SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    _user_client = UserTelegramClient(
        None if IS_ONLY_BOT else str(TELETHON_SESSION_PATH),
        api_id=API_ID,
        api_hash=API_HASH,
        raise_last_call_error=True,
    )
    return _user_client


def get_user_client() -> TelegramClient:
    if _user_client is None:
        raise RuntimeError("Telegram user client has not been initialized")
    return _user_client
