from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from common.db_json_fields import DBJsonFieldEncoder
from settings import (
    POSTGRES_DB,
    POSTGRES_HOST,
    POSTGRES_PASSWORD,
    POSTGRES_PORT,
    POSTGRES_USER,
)

_engine = None
_session_factory = None


def get_engine():
    global _engine
    if _engine is None:
        _engine = create_async_engine(
            URL.create(
                "postgresql+asyncpg",
                username=POSTGRES_USER,
                password=POSTGRES_PASSWORD,
                host=POSTGRES_HOST,
                port=POSTGRES_PORT,
                database=POSTGRES_DB,
            ),
            echo=False,
            pool_pre_ping=True,
            json_serializer=DBJsonFieldEncoder.json_dumper,
        )
    return _engine


def AsyncSessionLocal() -> AsyncSession:  # noqa: N802
    """Создаёт новую сессию, инициализируя движок при первом вызове."""
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False, class_=AsyncSession)
    return _session_factory()
