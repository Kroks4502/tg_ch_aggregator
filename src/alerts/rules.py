import logging
from collections.abc import Callable

from db import AsyncSessionLocal
from models import AlertRule

logger = logging.getLogger(__name__)


class RuleSchedulingError(RuntimeError):
    pass


async def create_counter_rule(
    *,
    user_id: int,
    category_id: int | None,
    config: dict,
    schedule: Callable[[AlertRule], None],
    unschedule: Callable[[AlertRule], None],
) -> AlertRule:
    async with AsyncSessionLocal() as session:
        rule = AlertRule(user_id=user_id, category_id=category_id, type="counter", config=config)
        session.add(rule)
        await session.flush()
        try:
            try:
                schedule(rule)
            except Exception as error:
                raise RuleSchedulingError(f"Could not schedule counter rule {rule.id}") from error
            await session.commit()
        except BaseException:
            _unschedule(rule, unschedule)
            raise
    return rule


async def delete_rule(rule_id: int, *, unschedule: Callable[[AlertRule], None]) -> AlertRule:
    async with AsyncSessionLocal() as session:
        rule = await session.get(AlertRule, rule_id, with_for_update=True)
        if rule is None:
            raise ValueError("Правило уже удалено.")
        await session.delete(rule)
        await session.commit()

    if rule.type == "counter":
        _unschedule(rule, unschedule)
    return rule


def _unschedule(rule: AlertRule, unschedule: Callable[[AlertRule], None]) -> None:
    try:
        unschedule(rule)
    except Exception:
        # The scheduled callback also removes itself if its rule no longer exists.
        logger.exception("Could not remove the scheduled job for rule %s", rule.id)
