"""baseline — полная схема после 22 yoyo-миграций

Revision ID: 0001
Revises:
Create Date: 2024-12-04 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "global_settings",
        sa.Column("key", sa.String(255), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("key", name="global_settings_pkey"),
    )
    op.create_table(
        "category",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.PrimaryKeyConstraint("id", name="category_pk"),
    )
    op.create_table(
        "user",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("username", sa.String(255), nullable=False),
        sa.Column("is_admin", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column(
            "last_interaction_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.PrimaryKeyConstraint("id", name="user_pk"),
    )
    op.create_table(
        "source",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("title_alias", sa.String(255), nullable=True),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("cleanup_list", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json")),
        sa.Column("is_rewrite", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default="false"),
        sa.ForeignKeyConstraint(["category_id"], ["category.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="source_pk"),
    )
    op.create_index("source_category_id", "source", ["category_id"])
    op.create_table(
        "filter",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("pattern", sa.String(255), nullable=False),
        sa.Column("type", sa.SmallInteger(), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(["source_id"], ["source.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("filter_source_id", "filter", ["source_id"])
    op.create_table(
        "alert_rule",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=True),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("config", JSONB(), nullable=False),
        sa.ForeignKeyConstraint(["category_id"], ["category.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("alert_rule_user_id_idx", "alert_rule", ["user_id"])
    op.create_index("alert_rule_category_id_idx", "alert_rule", ["category_id"])
    op.create_table(
        "alert_history",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "fired_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.Column("data", JSONB(), nullable=True),
        sa.Column("alert_rule_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["alert_rule_id"], ["alert_rule.id"]),
        sa.ForeignKeyConstraint(["category_id"], ["category.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("alert_history_category_id_idx", "alert_history", ["category_id"])
    op.create_index("alert_history_alert_rule_id_index", "alert_history", ["alert_rule_id"])
    op.create_table(
        "message_history",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=False),
        sa.Column("source_message_id", sa.BigInteger(), nullable=False),
        sa.Column("source_media_group_id", sa.String(255), nullable=True),
        sa.Column("source_forward_from_chat_id", sa.BigInteger(), nullable=True),
        sa.Column("source_forward_from_message_id", sa.BigInteger(), nullable=True),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("category_message_id", sa.BigInteger(), nullable=True),
        sa.Column("category_media_group_id", sa.String(255), nullable=True),
        sa.Column("category_message_rewritten", sa.Boolean(), nullable=True),
        sa.Column("repeat_history_id", sa.BigInteger(), nullable=True),
        sa.Column("filter_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("data", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.ForeignKeyConstraint(["category_id"], ["category.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["filter_id"], ["filter.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["repeat_history_id"], ["message_history.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_id"], ["source.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("message_history_category_id", "message_history", ["category_id"])
    op.create_index("message_history_filter_id", "message_history", ["filter_id"])
    op.create_index("message_history_idx_1", "message_history", ["source_id", "source_message_id"])
    op.create_index(
        "message_history_idx_2",
        "message_history",
        ["source_forward_from_chat_id", "source_forward_from_message_id"],
    )
    op.create_index(
        "message_history_category_media_group_id_idx",
        "message_history",
        ["category_media_group_id"],
    )
    op.create_index("message_history_created_at_idx", "message_history", ["created_at"])


def downgrade() -> None:
    op.drop_table("message_history")
    op.drop_table("alert_history")
    op.drop_table("alert_rule")
    op.drop_table("filter")
    op.drop_table("source")
    op.drop_table("user")
    op.drop_table("category")
    op.drop_table("global_settings")
