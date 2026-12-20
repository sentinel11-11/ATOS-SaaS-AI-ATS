"""Last 24 hours for the operator authenticated by amoCRM's signed request."""

from datetime import timedelta

from sqlalchemy import func, select

from ats.compat_observability import call_row, legacy_calls_query
from ats.models import Attempt, CampaignItem, Contact, InboundCall, Tenant, WidgetCall, now


def positive_id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    raw = str(value)
    return int(raw) if raw.isascii() and raw.isdigit() and 0 < len(raw) <= 18 and int(raw) > 0 else None


def cards_for(context, contact_id, account_id):
    context = context if isinstance(context, dict) else {}
    # A saved call can outlive a change of the CRM account binding.
    if "account_id" in context and positive_id(context["account_id"]) != account_id:
        return []
    cards = []

    def add(kind, ident):
        ident = positive_id(ident)
        labels = {"leads": "Сделка", "contacts": "Контакт", "companies": "Компания"}
        if isinstance(kind, str) and kind in labels and ident and not any(row["entity_type"] == kind and row["entity_id"] == ident for row in cards):
            cards.append({"entity_type": kind, "entity_id": ident,
                          "href": f"/{kind}/detail/{ident}", "label": labels[kind]})

    add(context.get("entity_type"), context.get("entity_id"))
    add("contacts", context.get("contact_id") or contact_id)
    return cards


def page_cards(db, tenant_id, calls, account_id):
    result = {}
    outgoing = [row["id"] for row in calls if row["source"] == "attempt"]
    incoming = [row["id"] for row in calls if row["source"] == "inbound"]
    if outgoing:
        rows = db.execute(select(Attempt.id, WidgetCall.crm_context, Contact.crm_contact_id).join(
            CampaignItem, (CampaignItem.id == Attempt.item_id) & (CampaignItem.tenant_id == Attempt.tenant_id),
        ).outerjoin(Contact, (Contact.id == CampaignItem.contact_id) & (Contact.tenant_id == Attempt.tenant_id)
        ).outerjoin(WidgetCall, (WidgetCall.campaign_id == CampaignItem.campaign_id)
                    & (WidgetCall.tenant_id == Attempt.tenant_id)
        ).where(Attempt.tenant_id == tenant_id, Attempt.id.in_(outgoing)))
        for ident, context, contact_id in rows:
            result[("attempt", str(ident))] = cards_for(context, contact_id, account_id)
    if incoming:
        rows = db.execute(select(InboundCall.id, InboundCall.crm_context, Contact.crm_contact_id).outerjoin(
            Contact, (Contact.id == InboundCall.contact_id) & (Contact.tenant_id == InboundCall.tenant_id),
        ).where(InboundCall.tenant_id == tenant_id, InboundCall.id.in_(incoming)))
        for ident, context, contact_id in rows:
            result[("inbound", str(ident))] = cards_for(context, contact_id, account_id)
    return result


def journal_page(db, auth, direction, offset, limit):
    until = now()
    since = until - timedelta(hours=24)
    rows = legacy_calls_query(auth.p)
    query = select(rows).where(
        rows.c.operator_id == str(auth.operator_id),
        rows.c.started_at >= since, rows.c.started_at <= until,
    )
    if direction != "all":
        query = query.where(rows.c.direction == direction)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    calls = [call_row(row) for row in db.execute(query.order_by(
        rows.c.started_at.desc(), rows.c.id.desc(), rows.c.source,
    ).offset(offset).limit(limit))]
    cards = page_cards(db, auth.p.tenant_id, calls, auth.account_id)
    fields = ("id", "source", "started_at", "ended_at", "contact_name", "contact_phone",
              "direction", "status", "outcome", "duration_sec", "answer_type")
    return {
        "ok": True, "operator_id": str(auth.operator_id), "amo_user_id": auth.amo_user_id,
        "from": since, "to": until, "timezone": db.get(Tenant, auth.p.tenant_id).timezone,
        "offset": offset, "limit": limit, "total": total, "has_more": offset + len(calls) < total,
        "calls": [{**{key: row[key] for key in fields}, "cards": cards.get((row["source"], str(row["id"])), [])} for row in calls],
    }
