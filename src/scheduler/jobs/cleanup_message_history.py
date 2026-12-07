import logging

from sqlalchemy import delete, text

from common.db_json_fields import PENDING_PUBLICATION
from db import AsyncSessionLocal, get_engine
from models import MessageHistory
from settings import MESSAGE_HISTORY_RETENTION_MONTHS

logger = logging.getLogger(__name__)


async def _vacuum_message_history() -> None:
    async with get_engine().connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        await conn.execute(text("VACUUM ANALYZE message_history"))
    logger.info("VACUUM ANALYZE message_history completed")


async def cleanup_message_history_job():
    months = MESSAGE_HISTORY_RETENTION_MONTHS
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            delete(MessageHistory).where(
                MessageHistory.created_at < text("NOW() - (:m * INTERVAL '1 month')").bindparams(m=months),
                MessageHistory.data[PENDING_PUBLICATION].as_boolean().is_not(True),
            )
        )
        deleted = result.rowcount
        await session.commit()

    logger.info(
        "message_history cleanup: deleted %s rows older than %s month(s)",
        deleted,
        months,
    )
    try:
        await _vacuum_message_history()
    except Exception:
        logger.exception("message_history cleanup: VACUUM ANALYZE failed")
        raise
