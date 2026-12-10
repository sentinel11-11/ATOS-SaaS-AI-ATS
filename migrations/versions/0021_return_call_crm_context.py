"""Keep the actual outbound CRM card on a subsequent incoming return call."""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("callback_affinity", "inbound_calls"):
        op.add_column(table, sa.Column("crm_context", sa.JSON, nullable=False, server_default="{}"))
    # Older affinities have no source ID. Only restore an unambiguous admitted
    # widget call with an actual customer-leg event near the stored dial time.
    # A newer prepared/failed request or another tenant's equal CRM ID cannot win.
    op.execute("""
        WITH candidates AS (
            SELECT a.tenant_id, a.phone, w.crm_context,
                count(*) OVER (PARTITION BY a.tenant_id, a.phone) AS matches
            FROM callback_affinity a
            JOIN widget_calls w ON w.tenant_id = a.tenant_id AND w.operator_id = a.last_operator_id
            JOIN campaign_items i ON i.tenant_id = w.tenant_id AND i.campaign_id = w.campaign_id
            JOIN call_attempts t ON t.tenant_id = i.tenant_id AND t.item_id = i.id
                AND t.phone = a.phone AND t.call_flow = a.call_flow
            WHERE a.expires_at > now() AND w.crm_context->>'phone' = a.phone
                AND w.crm_context->>'entity_type' IN ('leads','contacts','companies')
                AND w.crm_context->>'entity_id' ~ '^[1-9][0-9]*$'
                AND EXISTS (
                    SELECT FROM call_events e WHERE e.tenant_id = t.tenant_id AND e.attempt_id = t.id
                        AND e.event = CASE WHEN t.call_flow = 'standard' THEN 'dispatching'
                            ELSE 'callback_customer_created' END
                        AND e.created_at BETWEEN a.dialed_at - interval '3 seconds'
                            AND a.dialed_at + interval '3 seconds'
                )
        )
        UPDATE callback_affinity a SET crm_context = json_strip_nulls(json_build_object(
            'entity_type', c.crm_context->'entity_type', 'entity_id', c.crm_context->'entity_id',
            'contact_id', c.crm_context->'contact_id', 'contact_name', c.crm_context->'contact_name'
        )) FROM candidates c
        WHERE c.matches = 1 AND c.tenant_id = a.tenant_id AND c.phone = a.phone
    """)
    op.execute("""
        UPDATE inbound_calls i SET crm_context = a.crm_context
        FROM callback_affinity a, inbound_callbacks r
        WHERE r.inbound_id = i.id AND r.tenant_id = i.tenant_id
            AND a.tenant_id = i.tenant_id AND a.phone = i.phone
            AND a.last_operator_id = r.operator_id
            AND a.dialed_at <= i.created_at AND a.expires_at > i.created_at
    """)


def downgrade():
    op.drop_column("inbound_calls", "crm_context")
    op.drop_column("callback_affinity", "crm_context")
