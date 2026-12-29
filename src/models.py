from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Integer, LargeBinary, SmallInteger, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class GlobalSettings(Base):
    __tablename__ = "global_settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[list] = mapped_column(JSON)


class User(Base):
    __tablename__ = "user"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str] = mapped_column(String)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    last_interaction_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    def __str__(self) -> str:
        return self.username


class Category(Base):
    __tablename__ = "category"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    title: Mapped[str] = mapped_column(String)


class Source(Base):
    __tablename__ = "source"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    title_alias: Mapped[str | None] = mapped_column(String, nullable=True)
    category_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("category.id", ondelete="CASCADE"))
    cleanup_list: Mapped[list] = mapped_column(JSON, default=list)
    is_rewrite: Mapped[bool] = mapped_column(Boolean, default=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)

    category: Mapped["Category"] = relationship()


class Filter(Base):
    __tablename__ = "filter"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pattern: Mapped[str] = mapped_column(String)
    type: Mapped[int] = mapped_column(SmallInteger)
    source_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("source.id", ondelete="CASCADE"), nullable=True
    )


class AlertRule(Base):
    __tablename__ = "alert_rule"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user.id", ondelete="CASCADE"), index=True)
    category_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("category.id", ondelete="CASCADE"), nullable=True, index=True
    )
    type: Mapped[str] = mapped_column(String(32))
    config: Mapped[dict] = mapped_column(JSONB)


class AlertHistory(Base):
    __tablename__ = "alert_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("category.id", ondelete="CASCADE"), nullable=True, index=True
    )
    fired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    data: Mapped[dict] = mapped_column(JSONB)
    alert_rule_id: Mapped[int] = mapped_column(Integer)

    alert_rule: Mapped["AlertRule | None"] = relationship(
        primaryjoin="foreign(AlertHistory.alert_rule_id) == AlertRule.id", viewonly=True
    )


class MessageHistory(Base):
    __tablename__ = "message_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    source_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("source.id", ondelete="CASCADE"))
    source_message_id: Mapped[int] = mapped_column(BigInteger)
    source_media_group_id: Mapped[str | None] = mapped_column(String, nullable=True)
    source_forward_from_chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_forward_from_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    category_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("category.id", ondelete="CASCADE"))
    category_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    category_media_group_id: Mapped[str | None] = mapped_column(String, nullable=True)
    category_message_rewritten: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    repeat_history_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("message_history.id", ondelete="SET NULL"), nullable=True
    )
    filter_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("filter.id", ondelete="SET NULL"), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    data: Mapped[dict] = mapped_column(JSONB)

    source: Mapped["Source"] = relationship()
    category: Mapped["Category"] = relationship()
    filter: Mapped["Filter"] = relationship()


class TelegramOutbox(Base):
    __tablename__ = "telegram_outbox"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_id: Mapped[int] = mapped_column(BigInteger)
    group_id: Mapped[int | None] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error: Mapped[str | None] = mapped_column(String)


class TelegramInbox(Base):
    __tablename__ = "telegram_inbox"

    source_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(12), primary_key=True)
    revision: Mapped[str] = mapped_column(String(80), primary_key=True)
    payload: Mapped[bytes | None] = mapped_column(LargeBinary)
    outbox_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("telegram_outbox.id", ondelete="CASCADE"))
