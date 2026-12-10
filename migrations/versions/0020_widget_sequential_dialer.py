"""Ordered, signed per-operator browser dialer queues."""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "widget_dialers",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("tenant_id", sa.Uuid, sa.ForeignKey("tenants.id"), nullable=False, index=True),
        sa.Column("operator_id", sa.Uuid, nullable=False),
        sa.Column("amo_user_id", sa.BigInteger, nullable=False),
        sa.Column("client_request_id", sa.Uuid, nullable=False),
        sa.Column("browser_session_id", sa.Uuid),
        sa.Column("state", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("reason", sa.String(80), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("tenant_id", "id"),
        sa.UniqueConstraint("tenant_id", "operator_id", "client_request_id", name="uq_widget_dialer_request"),
        sa.ForeignKeyConstraint(["tenant_id", "operator_id"], ["operators.tenant_id", "operators.id"], ondelete="CASCADE"),
        sa.CheckConstraint("state IN ('draft','running','paused','completed','stopped')", name="ck_widget_dialer_state"),
    )
    op.create_index("uq_widget_dialer_open", "widget_dialers", ["tenant_id", "operator_id"], unique=True,
                    postgresql_where=sa.text("state IN ('draft','running','paused')"))
    op.create_table(
        "widget_dialer_items",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("tenant_id", sa.Uuid, sa.ForeignKey("tenants.id"), nullable=False, index=True),
        sa.Column("dialer_id", sa.Uuid, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        *(sa.Column(key, sa.BigInteger, nullable=False) for key in ("lead_id", "contact_id", "pipeline_id", "status_id")),
        sa.Column("lead_name", sa.String(120), nullable=False),
        sa.Column("contact_name", sa.String(120), nullable=False),
        sa.Column("phone", sa.String(16), nullable=False),
        sa.Column("state", sa.String(16), nullable=False, server_default="waiting"),
        sa.Column("reason", sa.String(80), nullable=False, server_default=""),
        sa.Column("call_id", sa.Uuid, sa.ForeignKey("widget_calls.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["tenant_id", "dialer_id"], ["widget_dialers.tenant_id", "widget_dialers.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("dialer_id", "position", name="uq_widget_dialer_position"),
        sa.UniqueConstraint("dialer_id", "contact_id", name="uq_widget_dialer_contact"),
        sa.UniqueConstraint("dialer_id", "phone", name="uq_widget_dialer_phone"),
        sa.CheckConstraint("position > 0", name="ck_widget_dialer_position"),
        sa.CheckConstraint("state IN ('waiting','active','completed','failed','skipped','removed')", name="ck_widget_dialer_item_state"),
    )
    op.create_index("ix_widget_dialer_queue", "widget_dialer_items", ["tenant_id", "dialer_id", "position"])
    op.create_index("uq_widget_dialer_active", "widget_dialer_items", ["dialer_id"], unique=True,
                    postgresql_where=sa.text("state = 'active'"))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM widget_dialers WHERE state IN ('draft','running','paused'))")):
        raise RuntimeError("Stop browser dialer queues before downgrading")
    op.drop_table("widget_dialer_items")
    op.drop_table("widget_dialers")
