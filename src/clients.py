from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from telethon import TelegramClient

from settings import API_HASH, API_ID, BOT_TOKEN, IS_ONLY_BOT, SESSIONS_DIR, TELETHON_SESSION_PATH

_user_client: TelegramClient | None = None
userbot_me_id: int | None = None


def create_bot() -> Bot:
    return Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


def create_user_client() -> TelegramClient:
    global _user_client
    if not IS_ONLY_BOT:
        SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    _user_client = TelegramClient(
        None if IS_ONLY_BOT else str(TELETHON_SESSION_PATH),
        api_id=API_ID,
        api_hash=API_HASH,
    )
    return _user_client


def get_user_client() -> TelegramClient:
    if _user_client is None:
        raise RuntimeError("Telegram user client has not been initialized")
    return _user_client
