"""Persist source events and forwarding commands."""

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
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_error", sa.String),
        sa.CheckConstraint("status IN ('pending', 'running', 'sending', 'done', 'reconcile')"),
    )
    op.create_index(
        "telegram_outbox_ready",
        "telegram_outbox",
        ["available_at", "id"],
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "telegram_outbox_finished", "telegram_outbox", ["finished_at"], postgresql_where=sa.text("status = 'done'")
    )
    op.create_table(
        "telegram_inbox",
        sa.Column("source_id", sa.BigInteger, primary_key=True),
        sa.Column("message_id", sa.BigInteger, primary_key=True),
        sa.Column("kind", sa.String(12), primary_key=True),
        sa.Column("revision", sa.String(80), primary_key=True),
        sa.Column("payload", sa.LargeBinary),
        sa.Column("outbox_id", sa.BigInteger, sa.ForeignKey("telegram_outbox.id", ondelete="CASCADE"), nullable=False),
    )
    op.create_index("telegram_inbox_outbox_id", "telegram_inbox", ["outbox_id"])
    op.create_index(
        "telegram_outbox_pending_group",
        "telegram_outbox",
        ["source_id", "group_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'new' AND group_id IS NOT NULL AND status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_table("telegram_inbox")
    op.drop_table("telegram_outbox")
