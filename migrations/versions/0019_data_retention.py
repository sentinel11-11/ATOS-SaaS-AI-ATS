"""Tenant storage policies, independent audio retention and durable file cleanup."""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "contacts",
        sa.Column(
            "last_activity_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.execute("UPDATE contacts SET last_activity_at = created_at")
    op.execute("""
        WITH activity AS (
          SELECT i.tenant_id, i.contact_id, max(a.created_at) AS touched
          FROM campaign_items i JOIN call_attempts a
            ON i.id = a.item_id AND i.tenant_id = a.tenant_id
          WHERE i.contact_id IS NOT NULL GROUP BY i.tenant_id, i.contact_id
          UNION ALL
          SELECT tenant_id, contact_id, max(updated_at) FROM inbound_calls
          WHERE contact_id IS NOT NULL GROUP BY tenant_id, contact_id
        ), latest AS (
          SELECT tenant_id, contact_id, max(touched) AS touched FROM activity
          GROUP BY tenant_id, contact_id
        )
        UPDATE contacts c SET last_activity_at = GREATEST(c.created_at, l.touched)
        FROM latest l WHERE c.id = l.contact_id AND c.tenant_id = l.tenant_id
    """)
    op.create_index("ix_contacts_retention", "contacts", ["tenant_id", "last_activity_at"])
    op.add_column("call_attempts", sa.Column("recording_purged_at", sa.DateTime(timezone=True)))
    op.add_column("recordings", sa.Column("source_attempt_id", sa.Uuid))
    op.alter_column("recordings", "attempt_id", existing_type=sa.Uuid, nullable=True)
    op.create_index("ix_recordings_retention", "recordings", ["tenant_id", "created_at"])
    op.create_table(
        "retention_policies",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("tenant_id", sa.Uuid, sa.ForeignKey("tenants.id"), nullable=False, index=True),
        *(
            sa.Column(name, sa.Integer, nullable=False, server_default="0")
            for name in (
                "contacts_days",
                "recordings_days",
                "call_history_days",
                "service_data_days",
            )
        ),
        sa.Column("callback_affinity_days", sa.Integer, nullable=False, server_default="7"),
        sa.Column("last_run_at", sa.DateTime(timezone=True)),
        sa.Column("last_result", sa.JSON, nullable=False, server_default="{}"),
        sa.UniqueConstraint("tenant_id"),
        *(
            sa.CheckConstraint(f"{name} BETWEEN 0 AND 3650")
            for name in (
                "contacts_days",
                "recordings_days",
                "call_history_days",
                "service_data_days",
            )
        ),
        sa.CheckConstraint("callback_affinity_days BETWEEN 1 AND 3650"),
    )
    op.create_table(
        "storage_deletions",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("tenant_id", sa.Uuid, sa.ForeignKey("tenants.id"), nullable=False, index=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("storage_key", sa.String(80), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(80), nullable=False, server_default=""),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "kind", "storage_key"),
        sa.CheckConstraint("kind IN ('recording','asterisk','media')"),
    )
    op.create_index("ix_storage_deletions_due", "storage_deletions", ["available_at"])


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            "SELECT EXISTS (SELECT FROM storage_deletions) OR "
            "EXISTS (SELECT FROM recordings WHERE attempt_id IS NULL)"
        )
    ):
        raise RuntimeError(
            "Pending file deletions or independent recordings exist; finish cleanup before downgrading"
        )
    op.drop_table("storage_deletions")
    op.drop_table("retention_policies")
    op.drop_index("ix_recordings_retention", "recordings")
    op.alter_column("recordings", "attempt_id", existing_type=sa.Uuid, nullable=False)
    op.drop_column("recordings", "source_attempt_id")
    op.drop_column("call_attempts", "recording_purged_at")
    op.drop_index("ix_contacts_retention", "contacts")
    op.drop_column("contacts", "last_activity_at")
