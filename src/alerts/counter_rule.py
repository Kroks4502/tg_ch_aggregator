from sqlalchemy import text

from alerts.configs import AlertCounterConfig, AlertCounterHistory
from common.dto import AlertNotification
from common.notifier_registry import get_alert_notifier
from db import AsyncSessionLocal
from models import AlertHistory, AlertRule


async def evaluation_counter_rule_job(rule_obj: AlertRule):
    """Задача оценки правила уведомления типа счётчик для планировщика."""
    config = AlertCounterConfig(**rule_obj.config)

    amount_messages = await _get_amount_messages(
        category_id=rule_obj.category_id,
        count_interval=config.count_interval,
    )
    if amount_messages > config.threshold:
        async with AsyncSessionLocal() as session:
            alert_obj = AlertHistory(
                category_id=rule_obj.category_id,
                data=AlertCounterHistory(
                    type=rule_obj.type,
                    user_id=rule_obj.user_id,
                    actual_amount_messages=amount_messages,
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


async def _get_amount_messages(category_id: int | None, count_interval: int) -> int:
    """Получить количество сообщений в категории за последний «count_interval» минут."""
    category_filter = "AND category_id = :category_id" if category_id else ""
    sql = text(f"""
        SELECT COALESCE(SUM(
            CASE WHEN source_media_group_id IS NOT NULL AND source_media_group_id != ''
                 THEN 1
                 ELSE t.amount
            END
        ), 0) AS amount
        FROM (
            SELECT source_media_group_id, COUNT(*) AS amount
            FROM message_history
            WHERE repeat_history_id IS NULL
              AND deleted_at IS NULL
              AND created_at > CURRENT_TIMESTAMP - (:count_interval * INTERVAL '1 minute')
              {category_filter}
            GROUP BY source_media_group_id
        ) t
    """)
    params = {"count_interval": count_interval}
    if category_id:
        params["category_id"] = category_id
    async with AsyncSessionLocal() as session:
        result = await session.scalar(sql, params)
    return int(result) if result else 0
