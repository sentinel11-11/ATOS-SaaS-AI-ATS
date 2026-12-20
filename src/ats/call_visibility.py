"""Server-side personal call visibility, independent of client supplied filters."""

from sqlalchemy import String, cast, func, or_, select, true

from ats.models import (
    Attempt,
    Campaign,
    CampaignItem,
    InboundCall,
    InboundCallback,
    Operator,
    QueueEntry,
    WidgetCall,
)


def operator_ids(p, *, text=False):
    column = cast(Operator.id, String) if text else Operator.id
    return select(column).where(Operator.tenant_id == p.tenant_id, Operator.user_id == p.user_id)


def attempt_operator_id():
    queue = select(QueueEntry.operator_id).where(
        QueueEntry.tenant_id == Attempt.tenant_id, QueueEntry.attempt_id == Attempt.id,
        QueueEntry.operator_id.is_not(None),
    ).limit(1).correlate(Attempt).scalar_subquery()
    widget = select(WidgetCall.operator_id).join(
        CampaignItem, (CampaignItem.campaign_id == WidgetCall.campaign_id)
        & (CampaignItem.tenant_id == WidgetCall.tenant_id),
    ).where(CampaignItem.id == Attempt.item_id, WidgetCall.tenant_id == Attempt.tenant_id,
            WidgetCall.operator_id.is_not(None)).limit(1).correlate(Attempt).scalar_subquery()
    return func.coalesce(cast(queue, String), cast(widget, String),
                         Attempt.route_snapshot["operator_id"].as_string(), "")


def attempt_visible(p):
    return true() if p.role == "admin" else attempt_operator_id().in_(operator_ids(p, text=True))


def visible_attempt_ids(p):
    return select(Attempt.id).where(Attempt.tenant_id == p.tenant_id, attempt_visible(p))


def inbound_visible(p):
    if p.role == "admin":
        return true()
    return select(InboundCallback.inbound_id).where(
        InboundCallback.tenant_id == p.tenant_id, InboundCallback.inbound_id == InboundCall.id,
        InboundCallback.operator_id.in_(operator_ids(p)),
    ).correlate(InboundCall).exists()


def visible_campaign_ids(p):
    owned_items = select(CampaignItem.campaign_id).join(
        Attempt, (Attempt.item_id == CampaignItem.id) & (Attempt.tenant_id == CampaignItem.tenant_id),
    ).where(CampaignItem.tenant_id == p.tenant_id, attempt_visible(p))
    return select(Campaign.id).where(Campaign.tenant_id == p.tenant_id, true() if p.role == "admin" else or_(
        Campaign.id.in_(owned_items),
        Campaign.schedule["operator_id"].as_string().in_(operator_ids(p, text=True)),
        Campaign.id.in_(select(WidgetCall.campaign_id).where(
            WidgetCall.tenant_id == p.tenant_id, WidgetCall.operator_id.in_(operator_ids(p)),
        )),
    ))


def item_visible(p):
    if p.role == "admin":
        return true()
    assigned = select(Campaign.id).where(Campaign.tenant_id == p.tenant_id,
        Campaign.schedule["operator_id"].as_string().in_(operator_ids(p, text=True)))
    return or_(CampaignItem.campaign_id.in_(assigned), CampaignItem.id.in_(
        select(Attempt.item_id).where(Attempt.tenant_id == p.tenant_id, attempt_visible(p)),
    ))
