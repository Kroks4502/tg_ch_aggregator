from sqlalchemy.orm import selectinload

from common.menu_paths import ALERT_DETAIL_PATH
from db import AsyncSessionLocal
from models import AlertHistory
from plugins.bot import router
from plugins.bot.handlers.alert_rules.alert.alert_counter import (
    get_alert_counter_messages,
)
from plugins.bot.handlers.alert_rules.alert.alert_regex import get_alert_regex_message
from plugins.bot.menu import Menu


async def render_alert_view(menu: Menu, alert_id: int | None = None) -> str:
    """
    Заполнить переданный menu кнопками и вернуть текст уведомления по alert_id.
    Используется и обычным callback-handler'ом, и нотифаером при срабатывании
    правила (когда нужно отправить новое сообщение администратору).
    """
    if alert_id is None:
        alert_id = menu.path.get_value("a")

    async with AsyncSessionLocal() as session:
        alert_obj = await session.get(
            AlertHistory,
            alert_id,
            options=[selectinload(AlertHistory.alert_rule)],
        )

    if not alert_obj:
        return ""

    firing_right_now = not bool(menu.path.get_value("r"))
    rule_type = (alert_obj.data or {}).get("type")
    if not rule_type and alert_obj.alert_rule:
        rule_type = alert_obj.alert_rule.type

    if rule_type == "counter":
        return await get_alert_counter_messages(
            menu=menu,
            alert_obj=alert_obj,
            firing_right_now=firing_right_now,
        )

    if rule_type == "regex":
        return await get_alert_regex_message(
            menu=menu,
            alert_obj=alert_obj,
            firing_right_now=firing_right_now,
        )

    return ""


@router.page(
    path=ALERT_DETAIL_PATH.format(
        alert_id=r"\d+",
    ),
    pagination=True,
)
async def alert_detail(menu: Menu):
    return await render_alert_view(menu)
