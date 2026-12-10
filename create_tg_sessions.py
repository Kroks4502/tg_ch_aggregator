"""Create the Telethon user session or check whether the session contains an auth key."""

import argparse
import asyncio
import logging
import sqlite3
from getpass import getpass

from telethon import TelegramClient
from telethon.crypto import AuthKey
from telethon.sessions import MemorySession

from settings import API_HASH, API_ID, SESSIONS_DIR, TELETHON_SESSION_PATH

log = logging.getLogger(__name__)


async def create_telethon_session() -> None:
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(TELETHON_SESSION_PATH), API_ID, API_HASH)
    try:
        await client.start(
            phone=lambda: input("Enter the userbot phone number (with country code):\n"),
            code_callback=lambda: input("Enter the Telegram confirmation code:\n"),
            password=lambda: getpass("Enter the Telegram two-step verification password:\n"),
        )
        me = await client.get_me()
        log.info("Userbot authorized (id=%s). Session saved to %s", me.id, TELETHON_SESSION_PATH)
    finally:
        await client.disconnect()


async def check_telethon_session() -> None:
    try:
        with sqlite3.connect(f"{TELETHON_SESSION_PATH.as_uri()}?mode=ro", uri=True) as db:
            saved = db.execute(
                "SELECT dc_id, server_address, port, auth_key FROM sessions WHERE length(auth_key) > 0 LIMIT 1"
            ).fetchone()
    except sqlite3.Error:
        saved = None
    if not saved:
        raise SystemExit("Telethon session is missing or incomplete. Run python create_tg_sessions.py.")

    dc_id, server_address, port, auth_key = saved
    session = MemorySession()
    session.set_dc(dc_id, server_address, port)
    session.auth_key = AuthKey(auth_key)
    client = TelegramClient(session, API_ID, API_HASH)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise SystemExit("Telethon session is no longer authorized. Run python create_tg_sessions.py.")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify the saved authorization without prompting")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.check:
        asyncio.run(check_telethon_session())
    else:
        asyncio.run(create_telethon_session())
