from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject
from async_lru import alru_cache

from plugins.bot.validators import is_admin


@alru_cache(maxsize=512, ttl=60)
async def _is_admin_cached(user_id: int) -> bool:
    return await is_admin(user_id)


def invalidate_admin_cache(user_id: int) -> None:
    """Сбросить кеш прав администратора для пользователя."""
    _is_admin_cached.cache_invalidate(user_id)


class AdminOnlyMiddleware(BaseMiddleware):
    """Проверяет права на каждом административном действии, включая ввод в FSM."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, (CallbackQuery, Message)):
            if event.from_user is None or not await is_admin(event.from_user.id):
                await event.answer(text="⛔️ Доступ только для администраторов")
                return None

        return await handler(event, data)
