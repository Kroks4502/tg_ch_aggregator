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
            f"postgresql+asyncpg://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{POSTGRES_HOST}:{POSTGRES_PORT}/{POSTGRES_DB}",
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
