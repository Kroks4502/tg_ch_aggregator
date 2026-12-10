"""Align fresh Alembic installs with the final Yoyo schema."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE alert_history DROP CONSTRAINT IF EXISTS alert_history_alert_rule_id_fkey")
    op.execute("ALTER TABLE message_history ALTER COLUMN data SET DEFAULT '{}'::jsonb")
    op.execute("INSERT INTO global_settings (key, value) VALUES ('cleanup_list', '[]') ON CONFLICT (key) DO NOTHING")


def downgrade() -> None:
    # These changes match the Yoyo schema, which is also stamped as revision 0001.
    pass
