"""Persist the interval between consecutive browser dialer calls."""

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("widget_dialers", sa.Column("delay_seconds", sa.Integer, nullable=False, server_default="0"))
    op.add_column("widget_dialers", sa.Column("last_call_ended_at", sa.DateTime(timezone=True)))
    op.create_check_constraint("ck_widget_dialer_delay", "widget_dialers", "delay_seconds BETWEEN 0 AND 3600")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM widget_dialers WHERE state IN ('draft','running','paused') AND delay_seconds > 0)")):
        raise RuntimeError("Stop browser dialer queues with a delay before downgrading")
    op.drop_constraint("ck_widget_dialer_delay", "widget_dialers", type_="check")
    op.drop_column("widget_dialers", "last_call_ended_at")
    op.drop_column("widget_dialers", "delay_seconds")
