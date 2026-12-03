import logging

from sqlalchemy import select

from alerts.configs import AlertCounterConfig
from alerts.counter_rule import evaluation_counter_rule_job
from db import AsyncSessionLocal
from models import AlertRule
from scheduler import run

JOB_NAME_TMPL = "counter_alert_rule_{}"

logger = logging.getLogger(__name__)


async def add_all_evaluation_counter_rule_job():
    """Добавить все задачи оценки правил уведомлений на основе количества сообщений."""
    logger.debug("Starting job...")
    async with AsyncSessionLocal() as session:
        rules = (await session.scalars(select(AlertRule).where(AlertRule.type == "counter"))).all()
    for rule_obj in rules:
        add_evaluation_counter_rule_job(alert_rule=rule_obj)
    logger.debug("Job completed")


def add_evaluation_counter_rule_job(alert_rule: AlertRule):
    """Добавить задачу для оценки правила уведомления на основе количества сообщений."""
    logger.debug("Adding job for alert rule %s...", alert_rule.id)
    config = AlertCounterConfig(**alert_rule.config)
    rule_id = alert_rule.id

    async def job():
        async with AsyncSessionLocal() as session:
            rule_obj = await session.get(AlertRule, rule_id)
        if rule_obj:
            await evaluation_counter_rule_job(rule_obj)

    job_name = JOB_NAME_TMPL.format(alert_rule.id)
    run.scheduler.add_job(
        func=job,
        trigger="interval",
        minutes=config.job_interval,
        id=job_name,
        name=job_name,
        max_instances=1,
    )
    logger.info("Job for alert rule %s added", alert_rule.id)


def remove_evaluation_counter_rule_job(alert_rule_obj: AlertRule):
    """Удалить задачу для оценки правила уведомления на основе количества сообщений."""
    logger.debug("Removing job for alert rule %s...", alert_rule_obj.id)
    run.scheduler.remove_job(JOB_NAME_TMPL.format(alert_rule_obj.id))
    logger.info("Job for alert rule %s removed", alert_rule_obj.id)
