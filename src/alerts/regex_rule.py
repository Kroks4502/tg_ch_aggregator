import re

from sqlalchemy import or_, select

from alerts.configs import AlertRegexHistory, MatchData
from common.dto import AlertNotification
from common.notifier_registry import get_alert_notifier
from db import AsyncSessionLocal
from models import AlertHistory, AlertRule
from plugins.user.utils.telethon_helpers import msg_text, tl_message_to_dict


async def check_message_by_regex_alert_rule(category_id: int, message):
    text = msg_text(message)
    if not text:
        return

    async with AsyncSessionLocal() as session:
        rules = (
            await session.scalars(
                select(AlertRule).where(
                    or_(AlertRule.category_id == category_id, AlertRule.category_id.is_(None)),
                    AlertRule.type == "regex",
                )
            )
        ).all()

    for rule_obj in rules:
        match = None
        pattern = rule_obj.config["regex"]
        for match in re.finditer(pattern, str(text), flags=re.IGNORECASE):
            break

        if not match:
            continue

        async with AsyncSessionLocal() as session:
            alert_obj = AlertHistory(
                category_id=category_id,
                data=AlertRegexHistory(
                    type=rule_obj.type,
                    user_id=rule_obj.user_id,
                    message=tl_message_to_dict(message),
                    match=MatchData(
                        text=match[0],
                        start=match.start(),
                        end=match.end(),
                    ),
                    **rule_obj.config,
                ),
                alert_rule_id=rule_obj.id,
            )
            session.add(alert_obj)
            await session.commit()
            await session.refresh(alert_obj)

        await get_alert_notifier().alert(
            AlertNotification(
                alert_id=alert_obj.id,
                user_id=rule_obj.user_id,
            )
        )
