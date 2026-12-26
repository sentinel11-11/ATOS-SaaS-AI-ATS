"""Normalize provider events without granting outbound consent or dial permission."""

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from ats.domain import Problem
from ats.models import Audit, Contact, InboundCall, Outbox, Tenant, now
from ats.schemas import phone_e164


def normalize_phone(raw):
    value = str(raw).strip()
    digits = "".join(c for c in value if c.isdigit())
    if not value.startswith("+"):
        if len(digits) == 10:
            digits = "7" + digits
        elif len(digits) == 11 and digits.startswith("8"):
            digits = "7" + digits[1:]
    try:
        return phone_e164("+" + digits)
    except ValueError:
        return ""


def ingest_inbound(db, tenant_id, route, external_id, phone, destination, state, duration=0):
    if not tenant_id or not external_id or len(external_id) > 120:
        raise Problem(422, "invalid_inbound_event")
    if state not in {"ringing", "answered", "completed", "failed"}:
        raise Problem(422, "invalid_inbound_state")
    phone = normalize_phone(phone)
    db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    contact = (
        db.scalar(select(Contact).where(Contact.tenant_id == tenant_id, Contact.phone == phone))
        if phone
        else None
    )
    if phone and not contact:
        contact = Contact(tenant_id=tenant_id, phone=phone, name="Входящий звонок", consent=False)
        db.add(contact)
        db.flush()
    if contact:
        contact.last_activity_at = now()
    db.execute(
        insert(InboundCall)
        .values(
            id=uuid4(),
            tenant_id=tenant_id,
            route=route,
            external_id=external_id,
            phone=phone,
            destination=str(destination)[:32],
            contact_id=contact.id if contact else None,
            status="ringing",
            duration_seconds=0,
            created_at=now(),
            updated_at=now(),
        )
        .on_conflict_do_nothing()
    )
    row = db.scalar(
        select(InboundCall)
        .where(
            InboundCall.tenant_id == tenant_id,
            InboundCall.route == route,
            InboundCall.external_id == external_id,
        )
        .with_for_update()
    )
    if row.status not in {"completed", "failed"}:
        old = row.status
        if row.status != "answered" or state in {"completed", "failed"}:
            row.status = state
        row.duration_seconds, row.updated_at = max(0, min(int(duration), 86400)), now()
        if row.status != old:
            db.add(Audit(tenant_id=tenant_id, action=f"inbound.{row.status}", entity_id=row.id))
            if row.status in {"completed", "failed"}:
                db.add(
                    Outbox(
                        tenant_id=tenant_id,
                        kind="crm",
                        dedupe_key=f"crm-inbound:{row.id}",
                        payload={"inbound_id": str(row.id)},
                    )
                )
    return row


def handle_inbound_frame(factory, config, frame):
    """Match the caller's own Uniqueid. A child leg's Linkedid cannot end a call."""
    kind = frame.get("Event")
    tenant_id = config.telephony_tenant_id
    external = frame.get("Uniqueid")
    if not tenant_id or not external or kind not in {"Newchannel", "Newstate", "Hangup"}:
        return False
    if kind == "Newstate" and frame.get("ChannelStateDesc") != "Up":
        return False
    if kind != "Hangup" and (frame.get("Linkedid") not in (None, "", external)
                             or frame.get("Channel", "").startswith("PJSIP/mcm-cli-")):
        return False
    # The original channel can move to another context during fallback.
    # Only create a new record in a configured ingress context.
    ingress = config.inbound_enabled and frame.get("Context") in {
        name.strip() for name in config.inbound_contexts.split(",") if name.strip()
    }
    if kind == "Newchannel" and not ingress:
        return False
    with factory.begin() as db:
        if kind == "Hangup" or not ingress:
            from ats.inbound_callback import release_route
            from ats.models import InboundCallback

            ident = db.scalar(select(InboundCall.id).where(
                InboundCall.tenant_id == tenant_id, InboundCall.route == "multicom_ami",
                InboundCall.external_id == external,
            ))
            if not ident:
                return False
            # Reread after serialization with AGI answer/release. An earlier
            # observation may already be stale by the time the lock is acquired.
            db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
            call = db.get(InboundCall, ident, with_for_update=True)
            if not call or call.status in {"completed", "failed"}:
                return True
            if kind == "Hangup":
                offer = db.get(InboundCallback, call.id)
                if offer:
                    release_route(db, offer, hangup=True)
                    return True
                state = "completed" if call.status in {"answered", "connected"} or call.duration_seconds else "failed"
            else:
                state = "answered"
            ingest_inbound(db, tenant_id, call.route, external, call.phone, call.destination,
                           state, call.duration_seconds)
        else:
            ingest_inbound(db, tenant_id, "multicom_ami", external, frame.get("CallerIDNum", ""),
                           frame.get("Exten", ""), "ringing" if kind == "Newchannel" else "answered")
    return True
