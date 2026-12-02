"""Persist optional customer-side Asterisk AMD observations independently of call outcomes."""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "answer_detections",
        sa.Column("attempt_id", sa.Uuid, primary_key=True),
        sa.Column("tenant_id", sa.Uuid, sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="scheduled"),
        sa.Column("cause", sa.String(120), nullable=False, server_default=""),
        sa.Column("parameters", sa.JSON, nullable=False),
        sa.Column("endpoint", sa.String(100), nullable=False),
        sa.Column("channel", sa.String(160), nullable=False, server_default=""),
        sa.Column("uniqueid", sa.String(80), nullable=False, server_default=""),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["tenant_id", "attempt_id"], ["call_attempts.tenant_id", "call_attempts.id"]),
        sa.CheckConstraint("status IN ('scheduled','checking','HUMAN','MACHINE','NOTSURE','HANGUP','UNAVAILABLE')",
                           name="ck_answer_detection_status"),
    )
    op.create_index("ix_answer_detections_tenant_id", "answer_detections", ["tenant_id"])


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM answer_detections)")):
        raise RuntimeError("Answer detection history exists; archive it before downgrading")
    op.drop_table("answer_detections")
