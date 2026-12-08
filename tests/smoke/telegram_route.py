"""Prepare or validate the dedicated local forwarding route."""

import asyncio
import sys

from aiogram import Bot

from db import AsyncSessionLocal, get_engine
from models import Category, Source
from tests.smoke.conftest import channel_id, telegram_bot, validate_bot_access


async def check_route(source_id: int, category_id: int, *, prepare: bool = False, bot: Bot | None = None) -> None:
    engine = get_engine()
    try:
        async with AsyncSessionLocal() as session:
            category = await session.get(Category, category_id)
            source = await session.get(Source, source_id)
            if source and (source.category_id != category_id or source.is_deleted or not source.is_rewrite):
                raise ValueError(
                    "The source already exists with a different route, is deleted or is not in rewrite mode."
                )
            if category and source:
                return
            if not prepare:
                raise ValueError("The test route is missing. Run make prepare-test-forwarding.")
            if category is None:
                destination = await bot.get_chat(category_id)
                session.add(Category(id=category_id, title=destination.title))
                await session.flush()
            if source is None:
                origin = await bot.get_chat(source_id)
                session.add(Source(id=source_id, title=origin.title, category_id=category_id))
            await session.commit()
    finally:
        await engine.dispose()


async def main():
    source_id = channel_id("TEST_TELEGRAM_SOURCE_CHANNEL_ID")
    category_id = channel_id("TEST_TELEGRAM_AGGREGATOR_CHANNEL_ID")
    async with telegram_bot() as bot:
        await validate_bot_access(bot, source_id, category_id)
        await check_route(source_id, category_id, prepare=True, bot=bot)
    sys.stdout.write(f"Test route ready: {source_id} → {category_id}\n")


if __name__ == "__main__":
    from aiogram.exceptions import TelegramAPIError
    from aiogram.utils.token import TokenValidationError

    try:
        asyncio.run(main())
    except (ValueError, TelegramAPIError, TokenValidationError) as error:
        raise SystemExit(str(error)) from None
