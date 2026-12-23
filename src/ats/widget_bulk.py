"""Ordered browser dialer queues owned by the signed-in amoCRM manager."""

from contextlib import contextmanager
from datetime import timedelta
from math import ceil
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import select

from ats.adapters import AmoCRM, Rejected, Retryable
from ats.connections import settings_for_tenant
from ats.db import session
from ats.domain import Problem
from ats.models import Operator, Tenant, WidgetCall, WidgetDialer, WidgetDialerItem, now
from ats.schemas import phone_from_import
from ats.webrtc import device_for, pending_calls
from ats.widget_auth import widget_principal
from ats.widget_context import browser_online
from ats.widget_tags import MAX_SELECTED_TAGS, read_cursor, read_tags, require_tags, tagged_leads
from ats.workspace_service import audit

router = APIRouter(prefix="/api/v1/amo/widget/v2/dialer", tags=["sequential widget dialer"])
OPEN = {"draft", "running", "paused"}
MAX_ITEMS = 1000
SKIP_REASONS = {
    "contact_phone_mismatch", "crm_card_unavailable", "crm_contact_not_synced", "contact_not_in_card",
    "responsible_changed", "dialer_responsible_changed", "contact_blacklisted", "destination_not_allowed",
    "invalid_phone", "crm_phone_invalid", "contacts_not_callable",
}


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewDialer(Command):
    client_request_id: UUID
    delay_seconds: int = Field(default=0, ge=0, le=3600, strict=True)


class Selection(Command):
    lead_id: int = Field(gt=0)
    contact_id: int = Field(gt=0)
    phone: str = Field(max_length=32)


class AddItems(Command):
    items: list[Selection] = Field(min_length=1, max_length=100)


class Control(Command):
    action: Literal["start", "pause", "stop", "configure"]
    session_id: UUID | None = None
    delay_seconds: int | None = Field(default=None, ge=0, le=3600, strict=True)


class Next(Command):
    session_id: UUID


def tenant_lock(db, auth):
    db.scalar(select(Tenant).where(Tenant.id == auth.p.tenant_id).with_for_update())


def owned(db, auth, ident, *, lock=False):
    query = select(WidgetDialer).where(
        WidgetDialer.id == ident, WidgetDialer.tenant_id == auth.p.tenant_id,
        WidgetDialer.operator_id == auth.operator_id, WidgetDialer.amo_user_id == auth.amo_user_id,
    ).execution_options(populate_existing=True)
    result = db.scalar(query.with_for_update() if lock else query)
    if result is None:
        raise Problem(404, "not_found")
    return result


def members(db, batch):
    return db.scalars(select(WidgetDialerItem).where(
        WidgetDialerItem.tenant_id == batch.tenant_id, WidgetDialerItem.dialer_id == batch.id,
    ).order_by(WidgetDialerItem.position).execution_options(populate_existing=True)).all()


def reserved(db, tenant_id, operator_id):
    return db.scalar(select(WidgetDialer.id).where(
        WidgetDialer.tenant_id == tenant_id, WidgetDialer.operator_id == operator_id,
        WidgetDialer.state == "running",
    ).limit(1)) is not None


def release_offline(db, tenant_id):
    for batch in db.scalars(select(WidgetDialer).where(
        WidgetDialer.tenant_id == tenant_id, WidgetDialer.state == "running",
    ).with_for_update()):
        if not batch.browser_session_id or not browser_online(device_for(db, tenant_id, batch.operator_id, batch.browser_session_id)):
            batch.state, batch.reason, batch.updated_at = "paused", "responsible_browser_offline", now()


def reconcile(db, batch):
    from ats.api_widget import attempt_for, fail_unstarted_call, projection

    rows = members(db, batch)
    for item in rows:
        if item.state != "active":
            continue
        call = db.get(WidgetCall, item.call_id) if item.call_id else None
        if call is None:
            item.state, item.reason = "failed", "call_history_unavailable"
            batch.last_call_ended_at = now()
            continue
        state = projection(db, call)
        if state["state"] in {"ended", "failed"}:
            attempt = attempt_for(db, call)
            if not attempt:
                fail_unstarted_call(db, call, state["reason"] or "cancelled_by_user")
            item.state = "completed" if attempt and attempt.status == "completed" else "failed"
            item.reason = "" if item.state == "completed" else state["reason"]
            batch.last_call_ended_at = attempt.ended_at if attempt and attempt.ended_at else now()
        elif state["state"] == "reconciliation_required":
            batch.state, batch.reason = "paused", "reconciliation_required"
    if batch.state == "running" and not any(row.state in {"waiting", "active"} for row in rows):
        batch.state, batch.reason = "completed", ""
    return rows


def next_call_at(batch):
    if batch.delay_seconds and batch.last_call_ended_at:
        return batch.last_call_ended_at + timedelta(seconds=batch.delay_seconds)
    return None


def view(db, auth, batch):
    from ats.api_widget import call_response

    config = settings_for_tenant(db, auth.p.tenant_id)
    origin = config.amo_url.rstrip("/")
    rows = members(db, batch)
    current = next((row for row in rows if row.state == "active"), None)
    call = db.get(WidgetCall, current.call_id) if current and current.call_id else None
    due = next_call_at(batch) if batch.state == "running" and not current and any(row.state == "waiting" for row in rows) else None
    return {"ok": True, "batch": {
        "id": str(batch.id), "state": batch.state, "reason": batch.reason,
        "operator_id": str(batch.operator_id), "amo_user_id": batch.amo_user_id,
        "session_id": str(batch.browser_session_id) if batch.browser_session_id else None,
        "delay_seconds": batch.delay_seconds,
        "next_call_at": due.isoformat() if due else None,
        "wait_seconds": max(0, ceil((due - now()).total_seconds())) if due else 0,
        "items": [{"id": str(row.id), "position": row.position, "lead_id": row.lead_id,
                   "contact_id": row.contact_id, "pipeline_id": row.pipeline_id, "status_id": row.status_id,
                   "lead_name": row.lead_name, "contact_name": row.contact_name, "phone": row.phone,
                   "state": row.state, "reason": row.reason, "call_id": str(row.call_id) if row.call_id else None,
                   "contact_url": f"{origin}/contacts/detail/{row.contact_id}",
                   "lead_url": f"{origin}/leads/detail/{row.lead_id}"} for row in rows],
        "counts": {state: sum(row.state == state for row in rows) for state in
                   ("waiting", "active", "completed", "failed", "skipped", "removed")},
        "current_call": call_response(db, call, auth) if call else None,
    }}


@contextmanager
def crm_connection(db, auth):
    crm = AmoCRM(settings_for_tenant(db, auth.p.tenant_id))
    try:
        yield crm
    except (Rejected, Retryable) as exc:
        raise Problem(502, "crm_read_failed") from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise Problem(502, "crm_context_invalid") from exc
    finally:
        crm.close()


def id_filter(ids):
    return {f"filter[id][{i}]": ident for i, ident in enumerate(dict.fromkeys(ids))}


def contact_phones(raw):
    result = []
    for field in raw.get("custom_fields_values") or []:
        if str(field.get("field_code") or "").upper() != "PHONE":
            continue
        for value in field.get("values") or []:
            try:
                phone = phone_from_import(str(value.get("value") or ""))
            except ValueError:
                continue
            if phone not in result:
                result.append(phone)
    return result


def read_contacts(crm, ids):
    identifiers = list(dict.fromkeys(ids))
    rows = []
    for offset in range(0, len(identifiers), 100):
        response = crm.read("/api/v4/contacts", {**id_filter(identifiers[offset:offset+100]), "limit": 100})
        rows.extend(response.get("_embedded", {}).get("contacts", []))
    return {int(row["id"]): row for row in rows if not row.get("is_deleted") and not row.get("deleted_at")}


def linked_contacts(lead):
    return sorted(lead.get("_embedded", {}).get("contacts") or [], key=lambda row: not row.get("is_main"))


def candidate(lead, contact):
    phones = contact_phones(contact)
    return {"lead_id": int(lead["id"]), "lead_name": str(lead.get("name") or "Без названия")[:120],
            "contact_id": int(contact["id"]), "contact_name": str(contact.get("name") or "Без имени")[:120],
            "pipeline_id": int(lead.get("pipeline_id") or 0), "status_id": int(lead.get("status_id") or 0),
            "phone": phones[0] if phones else "", "phones": phones}


def card_status_field(raw):
    """The card's custom status is separate from the pipeline's system stage."""
    if (raw.get("type") not in {"select", "multiselect"} or "статус" not in str(raw.get("name") or "").casefold()
        or raw.get("is_deleted") or raw.get("is_archive") or not raw.get("id")):
        return None
    return {"id": int(raw["id"]), "name": str(raw["name"])[:120],
            "values": [{"id": int(value["id"]), "name": str(value.get("value") or "")[:120]}
                       for value in sorted(raw.get("enums") or [], key=lambda value: (int(value.get("sort") or 0), int(value["id"])))
                       if int(value["id"]) > 0]}


@router.get("/card-statuses")
def card_statuses(response: Response, auth=Depends(widget_principal), db=Depends(session)):
    response.headers["Cache-Control"] = "no-store"
    fields = []
    with crm_connection(db, auth) as crm:
        for page in range(1, 21):
            result = crm.read("/api/v4/leads/custom_fields", {"limit": 250, "page": page})
            for raw in result.get("_embedded", {}).get("custom_fields", []):
                field = card_status_field(raw)
                if field:
                    fields.append(field)
            if not result.get("_links", {}).get("next"):
                return {"ok": True, "fields": fields}
        raise Rejected("crm_custom_fields_page_limit")


def has_card_status(lead, field_id, value_id):
    return any(str(field.get("field_id")) == str(field_id)
               and any(str(value.get("enum_id")) == str(value_id) for value in field.get("values") or [])
               for field in lead.get("custom_fields_values") or [])


@router.get("/tags")
def tags(response: Response, auth=Depends(widget_principal), db=Depends(session)):
    response.headers["Cache-Control"] = "no-store"
    with crm_connection(db, auth) as crm:
        return {"ok": True, "tags": read_tags(crm)}


@router.get("/pipelines")
def pipelines(response: Response, auth=Depends(widget_principal), db=Depends(session)):
    response.headers["Cache-Control"] = "no-store"
    with crm_connection(db, auth) as crm:
        # amoCRM includes the system unsorted status even when it is disabled.
        # Its visibility belongs to the pipeline, independently of its name.
        rows = sorted(crm.pipelines(), key=lambda row: int(row.get("sort") or 0))
        return {"ok": True, "pipelines": [{"id": int(row["id"]), "name": str(row.get("name") or "")[:120],
            "statuses": [{"id": int(stage["id"]), "name": str(stage.get("name") or "")[:120]}
                         for stage in sorted(row.get("_embedded", {}).get("statuses") or row.get("statuses") or [],
                                             key=lambda stage: int(stage.get("sort") or 0))
                         if (stage.get("pipeline_id") is None or int(stage["pipeline_id"]) == int(row["id"]))
                         and (row.get("is_unsorted_on", False) or (
                             int(stage.get("type") or 0) != 1 and int(stage["id"]) != 1))
                         and not stage.get("is_deleted") and not stage.get("is_archive")]}
            for row in rows if not row.get("is_archive") and row.get("id")]}


@router.get("/deals")
def deals(response: Response, pipeline_id: int = Query(gt=0), status_id: int = Query(gt=0), page: int = Query(1, ge=1, le=10000),
          limit: int = Query(25, ge=1, le=100), card_status_field_id: int | None = Query(None, gt=0),
          card_status_value_id: int | None = Query(None, gt=0), tag_id: int | None = Query(None, gt=0),
          tag_ids: list[PositiveInt] | None = Query(None, max_length=MAX_SELECTED_TAGS),
          cursor: str | None = Query(None, max_length=20), auth=Depends(widget_principal), db=Depends(session)):
    response.headers["Cache-Control"] = "no-store"
    selected_tags = sorted(set(tag_ids or []) | ({tag_id} if tag_id is not None else set()))
    if len(selected_tags) > MAX_SELECTED_TAGS:
        raise Problem(422, "tag_selection_limit")
    if (card_status_field_id is None) != (card_status_value_id is None):
        raise Problem(422, "card_status_filter_incomplete")
    if cursor is not None:
        read_cursor(cursor)
        if not selected_tags:
            raise Problem(422, "tag_cursor_invalid")
    if selected_tags and page != 1 and cursor is None:
        raise Problem(422, "tag_cursor_required")
    with crm_connection(db, auth) as crm:
        params = {"filter[responsible_user_id][0]": auth.amo_user_id,
            "filter[statuses][0][pipeline_id]": pipeline_id, "filter[statuses][0][status_id]": status_id,
            "page": page, "limit": limit, "with": "contacts", "order[id]": "desc"}
        if card_status_field_id is not None:
            try:
                raw_field = crm.read(f"/api/v4/leads/custom_fields/{card_status_field_id}")
            except Rejected as exc:
                if exc.code == "crm_read_http_404":
                    raise Problem(409, "card_status_filter_changed") from exc
                raise
            field = card_status_field(raw_field)
            if not field or field["id"] != card_status_field_id or card_status_value_id not in {value["id"] for value in field["values"]}:
                raise Problem(409, "card_status_filter_changed")
            params[f"filter[custom_fields_values][{card_status_field_id}][0]"] = card_status_value_id
        def matches(row):
            return (int(row.get("responsible_user_id") or 0) == auth.amo_user_id
                and int(row.get("pipeline_id") or 0) == pipeline_id and int(row.get("status_id") or 0) == status_id
                and (card_status_field_id is None or has_card_status(row, card_status_field_id, card_status_value_id))
                and not row.get("is_deleted") and not row.get("deleted_at"))

        next_cursor = None
        if selected_tags:
            require_tags(crm, selected_tags)
            rows, next_cursor = tagged_leads(crm, params, selected_tags, cursor, limit, matches)
            has_more = next_cursor is not None
        else:
            response = crm.read("/api/v4/leads", params)
            rows = sorted((row for row in response.get("_embedded", {}).get("leads", []) if matches(row)),
                          key=lambda row: int(row["id"]), reverse=True)[:limit]
            has_more = bool(response.get("_links", {}).get("next"))
        ids = [int(link["id"]) for row in rows for link in linked_contacts(row)[:10]]
        by_id = read_contacts(crm, ids)
        result = []
        for row in rows:
            options = [by_id[int(link["id"])] for link in linked_contacts(row)[:10] if int(link["id"]) in by_id]
            chosen = next((contact for contact in options if contact_phones(contact)), options[0] if options else None)
            if chosen:
                result.append(candidate(row, chosen))
            else:
                result.append({"lead_id": int(row["id"]), "lead_name": str(row.get("name") or "Без названия")[:120],
                               "contact_id": None, "contact_name": "Нет контакта с телефоном", "phone": "", "phones": [],
                               "pipeline_id": pipeline_id, "status_id": status_id})
        return {"ok": True, "items": result, "page": page, "has_more": has_more,
                "tag_id": tag_id, "tag_ids": selected_tags, "tag_match": "any", "next_cursor": next_cursor}


@router.get("")
def current(auth=Depends(widget_principal), db=Depends(session)):
    tenant_lock(db, auth)
    release_offline(db, auth.p.tenant_id)
    batch = db.scalar(select(WidgetDialer).where(
        WidgetDialer.tenant_id == auth.p.tenant_id, WidgetDialer.operator_id == auth.operator_id,
        WidgetDialer.amo_user_id == auth.amo_user_id,
    ).order_by(WidgetDialer.created_at.desc(), WidgetDialer.id).limit(1))
    if batch:
        reconcile(db, batch)
    result = view(db, auth, batch) if batch else {"ok": True, "batch": None}
    db.commit()
    return result


@router.post("")
def create(data: NewDialer, auth=Depends(widget_principal), db=Depends(session)):
    tenant_lock(db, auth)
    for previous in db.scalars(select(WidgetDialer).where(
        WidgetDialer.tenant_id == auth.p.tenant_id, WidgetDialer.operator_id == auth.operator_id,
        WidgetDialer.state.in_(OPEN),
    ).with_for_update()):
        if previous.amo_user_id == auth.amo_user_id:
            result = view(db, auth, previous)
            db.commit()
            return result
        previous.state, previous.reason = "stopped", "responsible_changed"
    db.flush()
    batch = db.scalar(select(WidgetDialer).where(
        WidgetDialer.tenant_id == auth.p.tenant_id, WidgetDialer.operator_id == auth.operator_id,
        WidgetDialer.amo_user_id == auth.amo_user_id, WidgetDialer.client_request_id == data.client_request_id,
    ))
    if batch is None:
        batch = WidgetDialer(tenant_id=auth.p.tenant_id, operator_id=auth.operator_id,
                             amo_user_id=auth.amo_user_id, client_request_id=data.client_request_id,
                             delay_seconds=data.delay_seconds)
        db.add(batch)
        db.flush()
        audit(db, auth.p, "widget.dialer_created", batch.id)
    result = view(db, auth, batch)
    db.commit()
    return result


@router.post("/{ident}/items")
def add(ident: UUID, data: AddItems, auth=Depends(widget_principal), db=Depends(session)):
    owned(db, auth, ident)
    # Resolve IDs in batches, outside allocation locks. Never trust a browser's
    # owner, contact name, pipeline or proposed phone number.
    with crm_connection(db, auth) as crm:
        leads = crm.read("/api/v4/leads", {**id_filter(row.lead_id for row in data.items), "with": "contacts", "limit": 250})
        contacts = crm.read("/api/v4/contacts", {**id_filter(row.contact_id for row in data.items), "limit": 250})
        leads = {int(row["id"]): row for row in leads.get("_embedded", {}).get("leads", [])}
        contacts = {int(row["id"]): row for row in contacts.get("_embedded", {}).get("contacts", [])}
        resolved = []
        for selection in data.items:
            lead, contact = leads.get(selection.lead_id), contacts.get(selection.contact_id)
            if (not lead or int(lead.get("responsible_user_id") or 0) != auth.amo_user_id
                or lead.get("is_deleted") or lead.get("deleted_at")):
                raise Problem(403, "dialer_responsible_changed")
            if selection.contact_id not in {int(link["id"]) for link in linked_contacts(lead)}:
                raise Problem(403, "contact_not_in_card")
            if not contact or contact.get("is_deleted") or contact.get("deleted_at"):
                raise Problem(409, "crm_contact_not_synced")
            try:
                phone = phone_from_import(selection.phone)
            except ValueError as exc:
                raise Problem(422, "invalid_phone") from exc
            if phone not in contact_phones(contact):
                raise Problem(409, "contact_phone_mismatch")
            resolved.append({**candidate(lead, contact), "phone": phone})
    tenant_lock(db, auth)
    batch = owned(db, auth, ident, lock=True)
    if batch.state not in OPEN:
        raise Problem(409, "dialer_closed")
    old = members(db, batch)
    phones, contacts = {row.phone for row in old}, {row.contact_id for row in old}
    added = duplicates = created = 0
    position = max((row.position for row in old), default=0)
    for row in resolved:
        if row["phone"] in phones or row["contact_id"] in contacts:
            previous = next((item for item in old if item.phone == row["phone"] and item.contact_id == row["contact_id"]), None)
            if previous and previous.state == "removed":
                position += 1
                previous.position, previous.state, previous.reason = position, "waiting", ""
                for key, value in row.items():
                    if key != "phones":
                        setattr(previous, key, value)
                added += 1
                continue
            duplicates += 1
            continue
        if len(old) + created >= MAX_ITEMS:
            raise Problem(422, "dialer_queue_limit")
        position += 1
        db.add(WidgetDialerItem(tenant_id=batch.tenant_id, dialer_id=batch.id, position=position,
                               **{key: value for key, value in row.items() if key != "phones"}))
        phones.add(row["phone"])
        contacts.add(row["contact_id"])
        added += 1
        created += 1
    batch.updated_at = now()
    db.flush()
    result = {**view(db, auth, batch), "added": added, "duplicates": duplicates}
    db.commit()
    return result


@router.delete("/{ident}/items/{item_id}")
def remove(ident: UUID, item_id: UUID, auth=Depends(widget_principal), db=Depends(session)):
    tenant_lock(db, auth)
    batch = owned(db, auth, ident, lock=True)
    item = next((row for row in members(db, batch) if row.id == item_id), None)
    if item is None:
        raise Problem(404, "not_found")
    if item.state != "waiting":
        raise Problem(409, "dialer_item_started")
    item.state, item.reason = "removed", "removed_by_user"
    db.flush()
    result = view(db, auth, batch)
    db.commit()
    return result


@router.post("/{ident}/control")
def control(ident: UUID, data: Control, auth=Depends(widget_principal), db=Depends(session)):
    from ats.api_widget import require_agent

    tenant_lock(db, auth)
    batch = owned(db, auth, ident, lock=True)
    rows = reconcile(db, batch)
    if data.action == "start":
        if batch.state not in OPEN:
            raise Problem(409, "dialer_closed")
        if not data.session_id:
            raise Problem(422, "agent_session_required")
        require_agent(db, auth, data.session_id)
        if not browser_online(device_for(db, batch.tenant_id, batch.operator_id, data.session_id)):
            raise Problem(409, "responsible_browser_offline")
        if (batch.state == "running" and batch.browser_session_id != data.session_id
            and browser_online(device_for(db, batch.tenant_id, batch.operator_id, batch.browser_session_id))):
            raise Problem(409, "dialer_other_session")
        current_ids = {row.call_id for row in rows if row.state == "active"}
        if db.get(Operator, auth.operator_id).status != "free" and not current_ids:
            raise Problem(409, "operator_unavailable")
        if any(call.id not in current_ids or call.browser_session_id != data.session_id
               for call in pending_calls(db, db.get(Operator, auth.operator_id))):
            raise Problem(409, "operator_unavailable")
        if not any(row.state in {"waiting", "active"} for row in rows):
            raise Problem(409, "dialer_empty")
        batch.state, batch.reason, batch.browser_session_id = "running", "", data.session_id
    elif data.action == "configure":
        if batch.state not in OPEN:
            raise Problem(409, "dialer_closed")
        if data.delay_seconds is None:
            raise Problem(422, "dialer_delay_required")
    elif data.action == "pause":
        if batch.state in OPEN:
            batch.state, batch.reason = "paused", "paused_by_user"
    else:
        batch.state, batch.reason = "stopped", "stopped_by_user"
        for row in rows:
            if row.state == "waiting":
                row.state, row.reason = "skipped", "stopped_by_user"
    if data.action in {"start", "configure"} and data.delay_seconds is not None:
        batch.delay_seconds = data.delay_seconds
    batch.updated_at = now()
    audit(db, auth.p, "widget.dialer_" + data.action, batch.id)
    db.flush()
    result = view(db, auth, batch)
    db.commit()
    return result


def claim_item(db, auth, item_id, session_id, target_id):
    item = db.scalar(select(WidgetDialerItem).where(
        WidgetDialerItem.id == item_id, WidgetDialerItem.tenant_id == auth.p.tenant_id,
    ).with_for_update().execution_options(populate_existing=True))
    if item is None:
        raise Problem(404, "not_found")
    batch = owned(db, auth, item.dialer_id, lock=True)
    rows = reconcile(db, batch)
    if batch.state != "running" or batch.browser_session_id != session_id:
        raise Problem(409, "dialer_not_running")
    if target_id != auth.operator_id:
        raise Problem(409, "dialer_responsible_changed")
    first = next((row for row in rows if row.state == "waiting"), None)
    if item.state != "waiting" or first is None or first.id != item.id:
        raise Problem(409, "dialer_queue_changed")
    if any(row.state == "active" for row in rows) or pending_calls(db, db.get(Operator, auth.operator_id)):
        raise Problem(409, "operator_unavailable")
    due = next_call_at(batch)
    if due and due > now():
        raise Problem(409, "dialer_delay_active")
    return item


@router.post("/{ident}/next")
def advance(ident: UUID, data: Next, auth=Depends(widget_principal), db=Depends(session)):
    from ats.api_widget import CallCommand, prepare_call, require_agent

    tenant_lock(db, auth)
    batch = owned(db, auth, ident, lock=True)
    rows = reconcile(db, batch)
    require_agent(db, auth, data.session_id)
    if batch.state != "running":
        result = view(db, auth, batch)
        db.commit()
        return result
    if batch.browser_session_id != data.session_id:
        raise Problem(409, "dialer_other_session")
    if any(row.state == "active" for row in rows):
        result = view(db, auth, batch)
        db.commit()
        return result
    if not browser_online(device_for(db, batch.tenant_id, batch.operator_id, data.session_id)):
        batch.state, batch.reason = "paused", "responsible_browser_offline"
        result = view(db, auth, batch)
        db.commit()
        return result
    item = next((row for row in rows if row.state == "waiting"), None)
    if item is None:
        batch.state = "completed"
        result = view(db, auth, batch)
        db.commit()
        return result
    due = next_call_at(batch)
    if due and due > now():
        result = view(db, auth, batch)
        db.commit()
        return result
    item_id = item.id
    command = CallCommand(phone=item.phone, crm_contact_id=item.contact_id, mode="browser", client_request_id=item.id,
                          entity_type="leads", entity_id=item.lead_id, protocol_version=3, session_id=data.session_id)
    db.commit()  # CRM reads in prepare_call must never hold the tenant allocation mutex.
    try:
        prepare_call(command, auth, db, dialer_item_id=item_id)
    except Problem as exc:
        db.rollback()
        tenant_lock(db, auth)
        batch = owned(db, auth, ident, lock=True)
        item = db.get(WidgetDialerItem, item_id)
        if batch.state == "running" and batch.browser_session_id == data.session_id and item.state == "waiting":
            if exc.code in SKIP_REASONS:
                item.state, item.reason = "skipped", exc.code
            elif exc.code not in {"dialer_not_running", "dialer_queue_changed", "dialer_delay_active"}:
                batch.state, batch.reason = "paused", exc.code
        db.flush()
    batch = owned(db, auth, ident)
    result = view(db, auth, batch)
    db.commit()
    return result
