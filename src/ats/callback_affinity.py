"""Remember who actually placed the latest operator-assisted outbound call."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from ats.models import CallbackAffinity, CampaignItem, QueueEntry, WidgetCall
from ats.schemas import phone_e164

AFFINITY_TTL = timedelta(days=7)


def origin_context(db, attempt, operator_id):
    """Use the admitted card on this actual call, never a search by phone/name."""
    call = db.scalar(select(WidgetCall).join(CampaignItem, (
        CampaignItem.tenant_id == WidgetCall.tenant_id
    ) & (CampaignItem.campaign_id == WidgetCall.campaign_id)).where(
        CampaignItem.id == attempt.item_id, WidgetCall.tenant_id == attempt.tenant_id,
        WidgetCall.operator_id == operator_id,
    ))
    context = (call.crm_context or {}) if call else {}
    if context.get("phone") != attempt.phone or context.get("entity_type") not in {"leads", "contacts", "companies"}:
        return {}
    if not isinstance(context.get("entity_id"), int) or context["entity_id"] <= 0:
        return {}
    return {key: context[key] for key in ("entity_type", "entity_id", "contact_id", "contact_name") if key in context}


def remember_outbound(db, attempt, dialed_at):
    from ats.retention import callback_days

    try:
        phone = phone_e164(attempt.phone)
    except ValueError:
        return
    operator_id = db.scalar(select(QueueEntry.operator_id).where(
        QueueEntry.tenant_id == attempt.tenant_id, QueueEntry.attempt_id == attempt.id,
    ))
    if not operator_id:
        return
    statement = insert(CallbackAffinity).values(
        tenant_id=attempt.tenant_id, phone=phone, last_operator_id=operator_id,
        call_flow=attempt.call_flow, dialed_at=dialed_at,
        crm_context=origin_context(db, attempt, operator_id),
        expires_at=dialed_at + timedelta(days=callback_days(db, attempt.tenant_id)),
    )
    db.execute(statement.on_conflict_do_update(
        index_elements=[CallbackAffinity.tenant_id, CallbackAffinity.phone],
        set_={
            key: statement.excluded[key]
            for key in ("last_operator_id", "call_flow", "dialed_at", "expires_at", "crm_context")
        },
        where=CallbackAffinity.dialed_at < statement.excluded.dialed_at,
    ))
