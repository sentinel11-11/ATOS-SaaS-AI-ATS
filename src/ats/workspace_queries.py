"""Tenant-scoped read projections shared by workspace routes."""

from fastapi import Query
from fastapi.encoders import jsonable_encoder
from sqlalchemy import or_, select

from ats.models import (
    Attempt,
    Campaign,
    CampaignItem,
    Contact,
)
from ats.schemas import phone_from_import


def pagination(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    return offset, limit


def contact_search(q):
    matches = [
        Contact.name.ilike(f"%{q}%"),
        Contact.phone.contains(q),
        Contact.email.ilike(f"%{q}%"),
        Contact.group.ilike(f"%{q}%"),
    ]
    try:
        phone = phone_from_import(q)
    except ValueError:
        pass
    else:
        matches.append(Contact.phone.contains(phone))
    return or_(*matches)


def dated(query, column, since, until):
    if since:
        query = query.where(column >= since)
    if until:
        query = query.where(column < until)
    return query


def calls_query(p, q="", status="", campaign_id=None, since=None, until=None):
    from ats.call_visibility import attempt_visible

    query = (
        select(Attempt, Contact, Campaign)
        .join(
            CampaignItem,
            (CampaignItem.id == Attempt.item_id) & (CampaignItem.tenant_id == Attempt.tenant_id),
        )
        .outerjoin(
            Contact,
            (Contact.id == CampaignItem.contact_id) & (Contact.tenant_id == Attempt.tenant_id),
        )
        .join(
            Campaign,
            (Campaign.id == CampaignItem.campaign_id) & (Campaign.tenant_id == Attempt.tenant_id),
        )
        .where(Attempt.tenant_id == p.tenant_id, ~Attempt.hidden_from_journal, attempt_visible(p))
    )
    if q:
        query = query.where(
            or_(
                Attempt.contact_name.ilike(f"%{q}%"),
                Attempt.phone.contains(q),
                Contact.name.ilike(f"%{q}%"),
                Contact.phone.contains(q),
            )
        )
    if status:
        query = query.where(Attempt.status == status)
    if campaign_id:
        query = query.where(Campaign.id == campaign_id)
    return dated(query, Attempt.created_at, since, until)


def call_dict(attempt, contact, campaign):
    return {
        **jsonable_encoder(attempt),
        "contact_name": attempt.contact_name or (contact.name if contact else ""),
        "phone": attempt.phone or (contact.phone if contact else ""),
        "contact_id": contact.id if contact else None,
        "campaign_name": campaign.name,
        "campaign_id": campaign.id,
        "duration_seconds": max(0, int(((attempt.bridge_ended_at or attempt.ended_at) - attempt.answered_at).total_seconds()))
        if attempt.ended_at and attempt.answered_at
        else 0,
    }
