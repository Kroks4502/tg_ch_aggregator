"""Persist Telegram events and their delivery state in one queue."""

import sqlalchemy as sa

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "telegram_outbox",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("source_id", sa.BigInteger, nullable=False),
        sa.Column("group_id", sa.BigInteger),
        sa.Column("message_id", sa.BigInteger, nullable=False),
        sa.Column("original_source_id", sa.BigInteger),
        sa.Column("original_message_id", sa.BigInteger),
        sa.Column("revision", sa.String(80), nullable=False),
        sa.Column("payload", sa.LargeBinary),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_error", sa.String),
        sa.UniqueConstraint("source_id", "message_id", "kind", "revision", name="telegram_outbox_event_key"),
        sa.CheckConstraint(
            "status IN ('staged', 'pending', 'waiting_origin', 'running', 'sending', 'done', 'reconcile')"
        ),
    )
    op.create_index(
        "telegram_outbox_ready",
        "telegram_outbox",
        ["available_at", "id"],
        postgresql_where=sa.text("status IN ('pending', 'waiting_origin')"),
    )
    op.create_index(
        "telegram_outbox_finished", "telegram_outbox", ["finished_at"], postgresql_where=sa.text("status = 'done'")
    )
    op.create_index(
        "telegram_outbox_origin",
        "telegram_outbox",
        ["original_source_id", "original_message_id"],
        postgresql_where=sa.text("kind = 'new' AND status IN ('sending', 'reconcile')"),
    )
    op.create_index(
        "telegram_outbox_pending_group",
        "telegram_outbox",
        ["source_id", "group_id", "id"],
        postgresql_where=sa.text(
            "kind = 'new' AND group_id IS NOT NULL AND status IN ('staged', 'pending', 'waiting_origin')"
        ),
    )


def downgrade() -> None:
    op.drop_table("telegram_outbox")
