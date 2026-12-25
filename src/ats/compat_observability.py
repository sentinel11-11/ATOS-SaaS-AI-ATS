"""Legacy UI read contracts backed by tenant-scoped PostgreSQL projections.

The v2 names belong to the original React client. No legacy engine or SQLite
connection is used here. Joins/unions perform filtering and pagination before
serialization, so a large call history does not become a browser-sized query.
"""

import base64
import binascii
import io
from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Body, Depends, Query, Request, Response, UploadFile
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import (
    Boolean,
    Date,
    Integer,
    String,
    case,
    cast,
    extract,
    func,
    literal,
    or_,
    select,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import aliased

from ats import api_calls
from ats.amd import answer_type as amd_answer_type
from ats.amd2_quality import comparison
from ats.call_visibility import attempt_visible
from ats.db import session
from ats.domain import ACTIVE, DIAL_STATUSES, EVIDENCE_REQUIRED, Problem
from ats.models import (
    AnswerDetection,
    Attempt,
    Audit,
    CallerNumber,
    CallEvent,
    CallLeg,
    Campaign,
    CampaignItem,
    Contact,
    HistoricalCall,
    InboundCall,
    InboundCallback,
    Inbox,
    Operator,
    Outbox,
    QueueEntry,
    Recording,
    RuntimeLog,
    Tenant,
    User,
    WidgetCall,
    now,
)
from ats.repositories import TenantRepository
from ats.security import admin, principal
from ats.services import finish_attempt
from ats.spreadsheets import xlsx_document
from ats.workspace_service import audit, csv_document

router = APIRouter(prefix="/api/v2", tags=["legacy interface: journal and reports"])
_SUCCESS = {"completed", "done_ok", "operator_ok", "done_agent", "answered"}
_MISSED = {"missed", "failed", "busy", "no_answer", "not_available", "canceled", "cancelled"}
_LIVE_INBOUND = {"ringing", "answered", "accepted", "connected"}


_SHADOW_FIELDS = ("amd2_capture", "amd2_label", "amd2_reason", "amd2_version", "amd_operator", "amd_verified")


def _shadow_columns():
    params = AnswerDetection.parameters
    for key in _SHADOW_FIELDS:
        value = params["amd2"][key[5:]] if key in {"amd2_label", "amd2_reason", "amd2_version"} else params[key]
        yield func.coalesce(value.as_string(), "").label(key)


def legacy_calls_query(p):
    """One compatible row shape for current, incoming and imported calls."""
    # One customer leg per attempt (unique attempt_id, role). Joining it once
    # avoids repeating correlated answer subqueries in every report aggregate.
    customer = aliased(CallLeg, name="customer_leg")
    customer_dialed = customer.id.is_not(None) & (customer.status != "prepared")
    customer_answered = (customer.answered_at.is_not(None) | (customer.dial_status == "ANSWER")
                         | customer.entered_bridge_at.is_not(None))
    dispatched = select(CallEvent.id).where(
        CallEvent.tenant_id == Attempt.tenant_id, CallEvent.attempt_id == Attempt.id,
        CallEvent.event == "dispatching",
    ).correlate(Attempt).exists()
    callback = Attempt.call_flow.in_(["browser_callback", "mobile_callback"])
    network_answered = case(
        (customer_answered | AnswerDetection.started_at.is_not(None) | Attempt.bridged_at.is_not(None) | (~callback & Attempt.answered_at.is_not(None)), True),
        (Attempt.status == "failed", False), else_=None,
    )
    # PostgreSQL keeps UNION output expressions even in several count/group
    # plans. A per-row latest-file lookup rescanned recordings N times per
    # report query. Select the latest tenant file once as a unique join instead.
    recordings = select(Recording.attempt_id, cast(Recording.id, String).label("id")).where(
        Recording.tenant_id == p.tenant_id,
    ).distinct(Recording.attempt_id).order_by(
        Recording.attempt_id, Recording.created_at.desc(), Recording.id,
    ).subquery("latest_recordings")
    duration = case(
        (Attempt.agent_result["duration_unconfirmed"].as_boolean().is_(True), 0),
        (
            Attempt.answered_at.is_not(None) & Attempt.ended_at.is_not(None),
            func.greatest(0, extract("epoch", func.coalesce(Attempt.bridge_ended_at, Attempt.ended_at) - Attempt.answered_at)),
        ),
        else_=0,
    )
    current = (
        select(
            Attempt.id.label("id"),
            literal("attempt").label("source"),
            Attempt.created_at.label("started_at"),
            Attempt.ended_at.label("ended_at"),
            func.coalesce(func.nullif(Attempt.contact_name, ""), Contact.name).label("contact_name"),
            func.coalesce(func.nullif(Attempt.phone, ""), Contact.phone).label("contact_phone"),
            cast(Contact.id, String).label("contact_id"),
            Attempt.caller_number.label("caller_id"),
            cast(Campaign.id, String).label("campaign_id"),
            Campaign.name.label("camp_name"),
            Attempt.route.label("provider"),
            literal("out").label("direction"),
            Attempt.status.label("status"),
            func.coalesce(func.nullif(Attempt.result, ""), Attempt.status).label("result"),
            Attempt.reason.label("detail"),
            duration.label("duration_sec"),
            Attempt.external_id.label("external_call_id"),
            func.coalesce(
                case((WidgetCall.operator_id == Operator.id,
                      func.nullif(WidgetCall.crm_context["responsible_name"].as_string(), ""))),
                func.nullif(Operator.name, ""),
                func.nullif(WidgetCall.crm_context["responsible_name"].as_string(), ""),
                func.nullif(Attempt.route_snapshot["operator_name"].as_string(), ""), "",
            ).label("operator_name"),
            func.coalesce(cast(Operator.id, String), Attempt.route_snapshot["operator_id"].as_string(), "").label("operator_id"),
            func.coalesce(cast(Operator.user_id, String), "").label("operator_user_id"),
            case((callback, customer_dialed | Attempt.bridged_at.is_not(None)),
                 else_=dispatched | Attempt.external_id.is_not(None) | Attempt.status.in_(["accepted", "answered", "completed"])).label("customer_dialed"),
            network_answered.label("network_answered"),
            Attempt.bridged_at.is_not(None).label("operator_connected"),
            func.coalesce(literal("/api/v2/recordings/") + recordings.c.id, "").label("recording"),
            func.coalesce(AnswerDetection.status, "").label("amd_status"),
            func.coalesce(AnswerDetection.cause, "").label("amd_cause"),
            AnswerDetection.started_at.label("amd_started_at"),
            AnswerDetection.finished_at.label("amd_finished_at"),
            *_shadow_columns(),
        )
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
        .outerjoin(customer, (customer.attempt_id == Attempt.id)
                   & (customer.tenant_id == Attempt.tenant_id) & (customer.role == "customer"))
        .outerjoin(AnswerDetection, (AnswerDetection.attempt_id == Attempt.id)
                   & (AnswerDetection.tenant_id == Attempt.tenant_id))
        .outerjoin(recordings, recordings.c.attempt_id == Attempt.id)
        .outerjoin(QueueEntry, (QueueEntry.attempt_id == Attempt.id) & (QueueEntry.tenant_id == Attempt.tenant_id))
        .outerjoin(WidgetCall, (WidgetCall.campaign_id == Campaign.id) & (WidgetCall.tenant_id == Attempt.tenant_id))
        .outerjoin(Operator, (Operator.id == func.coalesce(QueueEntry.operator_id, WidgetCall.operator_id))
                   & (Operator.tenant_id == Attempt.tenant_id))
        .where(Attempt.tenant_id == p.tenant_id, ~Attempt.hidden_from_journal)
    )
    incoming = (
        select(
            InboundCall.id,
            literal("inbound"),
            InboundCall.created_at,
            case((InboundCall.status.not_in(_LIVE_INBOUND), InboundCall.updated_at), else_=None),
            func.coalesce(Contact.name, InboundCall.contact_snapshot["name"].as_string(), ""),
            InboundCall.phone,
            cast(InboundCall.contact_id, String),
            InboundCall.destination,
            literal(""),
            literal(""),
            InboundCall.route,
            literal("in"),
            InboundCall.status,
            InboundCall.status,
            literal(""),
            InboundCall.duration_seconds,
            InboundCall.external_id,
            func.coalesce(Operator.name, ""),
            func.coalesce(cast(Operator.id, String), ""),
            func.coalesce(cast(Operator.user_id, String), ""),
            literal(True),
            case((InboundCall.status.in_(["answered", "connected", "completed"]), True),
                 (InboundCall.status.in_(_MISSED), False), else_=None),
            InboundCallback.answered_at.is_not(None),
            literal(""),
            literal(""), literal(""), literal(None), literal(None), *(literal("") for _ in _SHADOW_FIELDS),
        )
        .outerjoin(
            Contact,
            (Contact.id == InboundCall.contact_id) & (Contact.tenant_id == InboundCall.tenant_id),
        )
        .outerjoin(InboundCallback, (InboundCallback.inbound_id == InboundCall.id)
                   & (InboundCallback.tenant_id == InboundCall.tenant_id))
        .outerjoin(Operator, (Operator.id == InboundCallback.operator_id)
                   & (Operator.tenant_id == InboundCall.tenant_id))
        .where(InboundCall.tenant_id == p.tenant_id, ~InboundCall.hidden_from_journal)
    )
    historical = select(
        HistoricalCall.id,
        literal("historical"),
        HistoricalCall.created_at,
        HistoricalCall.created_at,
        HistoricalCall.contact_name,
        HistoricalCall.phone,
        literal(""),
        literal(""),
        case(
            (HistoricalCall.campaign_name != "", literal("legacy:") + HistoricalCall.campaign_name),
            else_="",
        ),
        HistoricalCall.campaign_name,
        HistoricalCall.route,
        HistoricalCall.direction,
        HistoricalCall.status,
        func.coalesce(func.nullif(HistoricalCall.result, ""), HistoricalCall.status),
        literal(""),
        HistoricalCall.duration_seconds,
        literal(""),
        literal(""),
        literal(""),
        literal(""),
        literal(True),
        case((HistoricalCall.duration_seconds > 0, True),
             (HistoricalCall.status == "answered", True),
             (HistoricalCall.status.in_(_MISSED), False), else_=cast(literal(None), Boolean)),
        literal(False),
        literal(""),
        literal(""), literal(""), literal(None), literal(None), *(literal("") for _ in _SHADOW_FIELDS),
    ).where(HistoricalCall.tenant_id == p.tenant_id, ~HistoricalCall.hidden_from_journal)
    rows = union_all(current, incoming, historical).subquery("legacy_calls")
    if p.role != "admin":
        from ats.call_visibility import operator_ids

        rows = select(rows).where(rows.c.operator_id.in_(operator_ids(p, text=True))).subquery("personal_calls")
    return rows


def call_row(row):
    item = dict(row._mapping) if hasattr(row, "_mapping") else dict(row)
    item["campaign_id"] = item["campaign_id"] or 0
    item["duration_sec"] = max(0, int(item["duration_sec"] or 0))
    item["recording"] = item.get("recording", "")
    answered = item.get("network_answered")
    item["outcome"] = "reached" if answered is True else "not_reached" if answered is False else "unknown"
    status = item.get("amd_status", "")
    item["answer_type"] = amd_answer_type(status, item.get("status") in {"completed", "failed"})
    return jsonable_encoder(item)


def canonical_number(value):
    digits = func.regexp_replace(value, "[^0-9]", "", "g")
    return case((func.length(digits) == 11, func.right(digits, 10)), else_=digits)


def _answer_type(rows):
    return case((rows.c.amd_status == "HUMAN", "human"), (rows.c.amd_status == "MACHINE", "robot"),
                ((rows.c.amd_status == "checking") & rows.c.status.in_(["completed", "failed"]), "unknown"),
                (rows.c.amd_status == "checking", "checking"),
                (rows.c.amd_status.in_(["NOTSURE", "HANGUP", "UNAVAILABLE"]), "unknown"), else_="not_checked")


def filtered_calls(
    rows, p, *, only_campaigns=False, status="", campaign_id=None, scope="all", direction="",
    result_filter="", number="", pool_number="", operator_id=None, q="", route="",
    from_date=None, to_date=None, db=None, recording_state="", answer_type="", amd2_filter="",
):
    """The same predicates serve the journal, full exports and analytics."""
    query = select(rows)
    if answer_type:
        query = query.where(_answer_type(rows) == answer_type)
    if amd2_filter:
        c = rows.c
        query = query.where(c.source == "attempt", c.network_answered.is_(True),
                            c.status.in_(("completed", "failed")))
        if amd2_filter == "missing":
            query = query.where(c.amd2_capture != "", c.amd2_label == "")
        else:
            query = query.where(c.amd2_label != "")
            if amd2_filter == "disagree":
                classic = case((c.amd_status == "HUMAN", "human"), (c.amd_status == "MACHINE", "robot"),
                               else_="unknown")
                query = query.where(classic != c.amd2_label)
            elif amd2_filter == "unreviewed":
                query = query.where((c.amd_verified if p.role == "admin" else c.amd_operator) == "")
            elif amd2_filter == "audio":
                query = query.where(c.amd2_reason.in_(("silence", "operator_only", "customer_only",
                    "no_customer_signal", "tone", "busy_tone", "ringback")))
            elif amd2_filter in {"human", "robot", "unknown"}:
                query = query.where(c.amd2_label == amd2_filter)
    if only_campaigns:
        query = query.where(rows.c.campaign_id != "")
    if status:
        query = query.where(or_(rows.c.status == status, rows.c.result == status))
    if campaign_id:
        query = query.where(rows.c.campaign_id == str(campaign_id))
    if direction == "missed":
        query = query.where(rows.c.direction == "in", rows.c.network_answered.is_(False))
    elif direction:
        query = query.where(rows.c.direction == direction)
    if result_filter in {"reached", "not_reached", "unknown"}:
        value = {"reached": True, "not_reached": False, "unknown": None}[result_filter]
        query = query.where(rows.c.network_answered.is_(value))
    elif result_filter:
        query = query.where(func.lower(rows.c.result) == result_filter.lower())
    if operator_id:
        query = query.where(rows.c.operator_id == str(operator_id))
    if number:
        digits = "".join(c for c in number if c.isdigit())
        if digits:
            query = query.where(or_(
                func.regexp_replace(rows.c.contact_phone, "[^0-9]", "", "g").contains(digits, autoescape=True),
                canonical_number(rows.c.contact_phone) == (digits[-10:] if len(digits) == 11 else digits),
            ))
        else:
            query = query.where(literal(False))
    if pool_number:
        digits = "".join(c for c in pool_number if c.isdigit())
        query = query.where(canonical_number(rows.c.caller_id) == (digits[-10:] if len(digits) == 11 else digits))
    if q:
        query = query.where(or_(rows.c.contact_name.icontains(q, autoescape=True),
                                rows.c.contact_phone.contains(q, autoescape=True),
                                rows.c.caller_id.contains(q, autoescape=True)))
    if route:
        query = query.where(rows.c.provider == route)
    if recording_state == "available":
        query = query.where(rows.c.recording != "")
    elif recording_state == "missing":
        query = query.where(rows.c.recording == "")
    if scope == "external":
        query = query.where(rows.c.direction != "internal")
    elif scope == "internal":
        query = query.where(rows.c.direction == "internal")
    elif scope == "mine":
        query = query.where(rows.c.operator_user_id == str(p.user_id))
    if from_date or to_date:
        _, _, _, start, end = _period(db, p, from_date, to_date)
        query = query.where(rows.c.started_at >= start, rows.c.started_at < end)
    return query


def legacy_calls(db, p, *, phone=None, limit=500, offset=0, **filters):
    rows = legacy_calls_query(p)
    query = filtered_calls(rows, p, db=db, **filters)
    if phone:
        query = query.where(rows.c.contact_phone == phone)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    return {
        "ok": True,
        "calls": [
            call_row(row)
            for row in db.execute(
                query.order_by(rows.c.started_at.desc(), rows.c.id).offset(offset).limit(limit)
            )
        ],
        "total": total,
        "offset": offset,
        "limit": limit,
        "timezone": db.get(Tenant, p.tenant_id).timezone,
    }


class CallsFilter(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    limit: int = Field(500, ge=1, le=2000)
    offset: int = Field(0, ge=0)
    only_campaigns: bool = False
    status: str = Field("", max_length=120)
    campaign_id: UUID | None = None
    scope: str = Field("all", pattern=r"^(all|external|internal|mine)$")
    direction: str = Field("", pattern=r"^(|in|out|internal|missed)$")
    result_filter: str = Field("", alias="result", max_length=120)
    number: str = Field("", max_length=32)
    pool_number: str = Field("", max_length=32)
    operator_id: UUID | None = None
    route: str = Field("", max_length=32)
    q: str = Field("", max_length=120)
    recording_state: str = Field("", pattern=r"^(|available|missing)$")
    amd2_filter: Literal["", "analyzed", "unreviewed", "disagree", "audio", "missing", "human", "robot", "unknown"] = ""
    answer_type: str = Field("", pattern=r"^(|human|robot|unknown|not_checked|checking)$")
    from_date: str | None = Field(None, alias="from")
    to_date: str | None = Field(None, alias="to")


@router.post("/calls")
def calls_post(data: CallsFilter = Body(default_factory=CallsFilter), p=Depends(principal), db=Depends(session)):
    return legacy_calls(db, p, **data.model_dump())


@router.get("/calls")
def calls_get(
    data: Annotated[CallsFilter, Query()],
    p=Depends(principal),
    db=Depends(session),
):
    return legacy_calls(db, p, **data.model_dump())


@router.get("/call-filter-options")
def call_filter_options(p=Depends(principal), db=Depends(session)):
    return jsonable_encoder({
        "ok": True,
        "operators": [dict(row._mapping) for row in db.execute(select(Operator.id, Operator.name)
                      .where(Operator.tenant_id == p.tenant_id,
                             True if p.role == "admin" else Operator.user_id == p.user_id).order_by(Operator.name))],
        "numbers": [dict(row._mapping) for row in db.execute(select(CallerNumber.id, CallerNumber.phone, CallerNumber.label)
                    .where(CallerNumber.tenant_id == p.tenant_id).order_by(CallerNumber.phone))],
    })


@router.post("/calls/clear-non-campaign")
def clear_background(p=Depends(admin), db=Depends(session)):
    incoming = db.execute(
        update(InboundCall)
        .where(
            InboundCall.tenant_id == p.tenant_id,
            ~InboundCall.hidden_from_journal,
            InboundCall.status.not_in(_LIVE_INBOUND),
        )
        .values(hidden_from_journal=True)
    ).rowcount
    historical = db.execute(
        update(HistoricalCall)
        .where(
            HistoricalCall.tenant_id == p.tenant_id,
            ~HistoricalCall.hidden_from_journal,
            HistoricalCall.campaign_name == "",
        )
        .values(hidden_from_journal=True)
    ).rowcount
    audit(db, p, "call.background_cleared")
    db.commit()
    return {"ok": True, "cleared": incoming + historical}

@router.post("/calls/reconcile-stale")
def reconcile_stale_calls(p=Depends(admin), db=Depends(session)):
    """Close provider calls that have had no state update for 15 minutes."""
    db.scalar(select(Tenant).where(Tenant.id == p.tenant_id).with_for_update())
    cutoff = now() - timedelta(minutes=15)
    rows = db.scalars(select(Attempt).where(Attempt.tenant_id == p.tenant_id, Attempt.status.in_(ACTIVE), Attempt.updated_at < cutoff).with_for_update()).all()
    requires_evidence = 0
    for row in rows:
        if row.reason in EVIDENCE_REQUIRED or (row.call_flow in {"mobile_callback", "browser_callback"} and row.status != "prepared"):
            if row.reason not in EVIDENCE_REQUIRED:
                from ats.workspace_service import event

                row.status, row.reason, row.updated_at = "unknown", "callback_evidence_missing", now()
                event(db, row, "unknown", row.reason)
            requires_evidence += 1
            continue
        finish_attempt(db, row, "failed", "stale_call_reconciled")
    audit(db, p, "call.stale_reconciled")
    db.commit()
    return {
        "ok": True, "reconciled": len(rows) - requires_evidence,
        "requires_evidence": requires_evidence,
    }


@router.post("/calls/clear-journal")
def clear_journal(p=Depends(admin), db=Depends(session)):
    """Hide all terminal calls from the journal while retaining audit data."""
    active_attempts = db.scalar(
        select(func.count())
        .select_from(Attempt)
        .where(Attempt.tenant_id == p.tenant_id, Attempt.status.in_(ACTIVE))
    )
    active_inbound = db.scalar(
        select(func.count())
        .select_from(InboundCall)
        .where(InboundCall.tenant_id == p.tenant_id, InboundCall.status.in_(_LIVE_INBOUND))
    )
    if active_attempts or active_inbound:
        raise Problem(409, "active_calls_must_be_reconciled")
    attempts = db.execute(
        update(Attempt)
        .where(
            Attempt.tenant_id == p.tenant_id,
            ~Attempt.hidden_from_journal,
            Attempt.status.not_in(ACTIVE),
        )
        .values(hidden_from_journal=True)
    ).rowcount
    incoming = db.execute(
        update(InboundCall)
        .where(InboundCall.tenant_id == p.tenant_id, ~InboundCall.hidden_from_journal)
        .values(hidden_from_journal=True)
    ).rowcount
    historical = db.execute(
        update(HistoricalCall)
        .where(HistoricalCall.tenant_id == p.tenant_id, ~HistoricalCall.hidden_from_journal)
        .values(hidden_from_journal=True)
    ).rowcount
    audit(db, p, "call.journal_cleared")
    db.commit()
    return {"ok": True, "cleared": attempts + incoming + historical,
            "attempts": attempts, "inbound": incoming, "historical": historical}


class AmdReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Literal["human", "robot", "silence", "ringback", "one_way", "unknown", ""]


@router.post("/calls/{call_id}/amd-review")
def review_amd(call_id: UUID, data: AmdReview, p=Depends(principal), db=Depends(session)):
    if p.role not in {"admin", "operator"}:
        raise Problem(403, "forbidden")
    # Same ownership as a journal read. The actor cannot pick the verification tier.
    db.scalar(select(Tenant.id).where(Tenant.id == p.tenant_id).with_for_update())
    attempt = db.scalar(select(Attempt).where(
        Attempt.id == call_id, Attempt.tenant_id == p.tenant_id,
        ~Attempt.hidden_from_journal, attempt_visible(p)).with_for_update())
    if not attempt:
        raise Problem(404, "not_found")
    detection = db.get(AnswerDetection, call_id, with_for_update=True)
    if not detection or detection.tenant_id != p.tenant_id:
        raise Problem(404, "not_found")
    if attempt.status not in {"completed", "failed"} or not attempt.ended_at:
        raise Problem(409, "call_not_finished")
    customer_answered = db.scalar(select(CallLeg.id).where(
        CallLeg.attempt_id == call_id, CallLeg.tenant_id == p.tenant_id, CallLeg.role == "customer",
        or_(CallLeg.answered_at.is_not(None), CallLeg.dial_status == "ANSWER", CallLeg.entered_bridge_at.is_not(None))))
    if not (customer_answered or detection.started_at or attempt.bridged_at or
            (attempt.call_flow not in {"mobile_callback", "browser_callback"} and attempt.answered_at)):
        raise Problem(409, "customer_not_answered")
    key = "amd_verified" if p.role == "admin" else "amd_operator"
    detection.parameters = {**detection.parameters, key: data.label}
    audit(db, p, f"{key}.{data.label or 'cleared'}", call_id)
    db.commit()
    return {"ok": True, key: data.label}


@router.get("/calls/{call_id}/timeline")
def timeline(call_id: UUID, p=Depends(principal), db=Depends(session)):
    rows = legacy_calls_query(p)
    call = db.execute(select(rows).where(rows.c.id == call_id)).first()
    if not call:
        raise Problem(404, "not_found")
    call = call_row(call)
    repo = TenantRepository(db, p.tenant_id)
    events = []
    if call["source"] == "attempt":
        observation = db.get(AnswerDetection, call_id)
        if observation and observation.tenant_id == p.tenant_id:
            if call["status"] in {"completed", "failed"} and call["ended_at"] and call["network_answered"]:
                call["amd_review_key"] = "amd_verified" if p.role == "admin" else "amd_operator"
            if "amd2" in observation.parameters:
                call["amd2"] = observation.parameters["amd2"]
        for event in db.scalars(
            repo.query(CallEvent).where(CallEvent.attempt_id == call_id)
            .order_by(CallEvent.created_at, CallEvent.id).limit(2000)
        ):
            events.append({
                "fingerprint": str(event.id), "event_type": event.event,
                "received_at": event.created_at, "detail": event.detail,
                "status": "processed", "payload": {"detail": event.detail},
            })
    if call["external_call_id"]:
        for event in db.scalars(
            repo.query(Inbox).where(
                Inbox.external_id == call["external_call_id"], Inbox.route == call["provider"],
            ).order_by(Inbox.received_at, Inbox.id).limit(2000)
        ):
            # Provider payloads can contain tokens and personal metadata. The
            # timeline exposes only the normalized event envelope.
            envelope = {
                "fingerprint": event.event_key, "event_type": event.event,
                "external_call_id": event.external_id, "received_at": event.received_at,
                "status": event.status, "payload": {},
            }
            for key in ("hangup_cause", "originate_reason"):
                value = (event.payload or {}).get(key)
                if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 255:
                    envelope[key] = value
            dial_status = (event.payload or {}).get("dial_status")
            if isinstance(dial_status, str) and dial_status in DIAL_STATUSES:
                envelope["dial_status"] = dial_status
            events.append(envelope)
    events.sort(key=lambda e: (e["received_at"], e["fingerprint"]))
    recordings = db.scalars(
        repo.query(Recording).where(Recording.attempt_id == call_id)
        .order_by(Recording.created_at).limit(100)
    ).all()
    acd = db.scalars(repo.query(QueueEntry).where(QueueEntry.attempt_id == call_id)).all()
    from ats.callbacks import leg_projection

    return {
        "ok": True, "call": call, "events": jsonable_encoder(events),
        "legs": jsonable_encoder(leg_projection(db, p, call_id)) if call["source"] == "attempt" else [],
        "acd": jsonable_encoder(acd),
        "recordings": [
            {"id": r.id, "url": f"/api/v2/recordings/{r.id}", "content_type": r.content_type,
             "size_bytes": r.size_bytes} for r in recordings
        ],
    }


@router.get("/recordings/{recording_id}")
def recording(recording_id: UUID, download: bool = False, p=Depends(principal), db=Depends(session)):
    return api_calls.recording_download(recording_id=recording_id, download=download, p=p, db=db)


@router.get("/calls/{call_id}/recording")
def call_recording(call_id: UUID, p=Depends(principal), db=Depends(session)):
    repo = TenantRepository(db, p.tenant_id)
    repo.get(Attempt, call_id)
    row = db.scalar(
        repo.query(Recording).where(Recording.attempt_id == call_id)
        .order_by(Recording.created_at.desc()).limit(1)
    )
    if not row:
        raise Problem(404, "recording_not_found")
    return api_calls.recording_download(recording_id=row.id, p=p, db=db)


class RecordingUpload(BaseModel):
    call_id: UUID
    filename: str = Field("recording.wav", max_length=240)
    data_b64: str = Field(max_length=14 * 1024 * 1024)


@router.post("/calls/recording")
async def recording_upload(data: RecordingUpload, p=Depends(admin), db=Depends(session)):
    try:
        content = base64.b64decode(data.data_b64, validate=True)
    except (ValueError, binascii.Error):
        raise Problem(422, "invalid_recording_base64") from None
    if len(content) > 10 * 1024 * 1024:
        raise Problem(413, "recording_too_large")
    row = await api_calls.recording_upload(
        attempt_id=data.call_id, request=None,
        file=UploadFile(filename=data.filename, file=io.BytesIO(content)), p=p, db=db,
    )
    return {"ok": True, "recording": f"/api/v2/recordings/{row.id}", "id": row.id}


def _period(db, p, from_date=None, to_date=None):
    timezone = ZoneInfo(db.get(Tenant, p.tenant_id).timezone)
    today = now().astimezone(timezone).date()
    try:
        start = date.fromisoformat(from_date) if from_date else today
        end = date.fromisoformat(to_date) if to_date else today
    except ValueError:
        raise Problem(400, "bad_range") from None
    if start > end or (end - start).days > 366:
        raise Problem(400, "bad_range")
    return (
        start, end, timezone,
        datetime.combine(start, time.min, timezone),
        datetime.combine(end + timedelta(days=1), time.min, timezone),
    )


@router.get("/dashboard")
def dashboard(p=Depends(principal), db=Depends(session)):
    from ats.call_visibility import operator_ids, visible_attempt_ids, visible_campaign_ids
    from ats.connections import settings_for_tenant

    config = settings_for_tenant(db, p.tenant_id)
    _, _, _, start, end = _period(db, p)
    rows = legacy_calls_query(p)
    today = db.execute(
        select(func.count(), func.count().filter(rows.c.result.in_(_SUCCESS)))
        .select_from(rows).where(rows.c.started_at >= start, rows.c.started_at < end)
    ).one()
    active = db.execute(
        select(rows).where(
            or_(
                (rows.c.source == "attempt") & rows.c.status.in_(ACTIVE),
                (rows.c.source == "inbound") & rows.c.status.in_(_LIVE_INBOUND),
            )
        ).order_by(rows.c.started_at.desc()).limit(100)
    ).all()
    repo = TenantRepository(db, p.tenant_id)
    numbers = db.execute(
        select(func.count(), func.count().filter(
            CallerNumber.enabled & CallerNumber.verified & ~CallerNumber.quarantined
        )).where(CallerNumber.tenant_id == p.tenant_id)
    ).one()
    operators = db.scalars(repo.query(Operator).join(
        User, (User.id == Operator.user_id) & (User.tenant_id == Operator.tenant_id)
    ).where(User.active, ~User.archived, User.role == "operator",
            True if p.role == "admin" else User.id == p.user_id).order_by(Operator.name).limit(1000)).all()
    items = dict(db.execute(
        select(CampaignItem.status, func.count()).where(CampaignItem.tenant_id == p.tenant_id,
            True if p.role == "admin" else CampaignItem.id.in_(select(Attempt.item_id).where(
                Attempt.tenant_id == p.tenant_id, Attempt.id.in_(visible_attempt_ids(p)),
            )))
        .group_by(CampaignItem.status)
    ).all())
    return {
        "ok": True,
        "campaigns_running": db.scalar(select(func.count()).select_from(Campaign).where(
            Campaign.tenant_id == p.tenant_id, Campaign.status == "running", ~Campaign.archived,
            Campaign.id.in_(visible_campaign_ids(p)),
        )),
        "calls_today": today[0], "ok_today": today[1], "items": items,
        "active_channels": len(active), "active_channels_count": len(active),
        "active_calls": [call_row(row) for row in active],
        "numbers_summary": {"total_count": numbers[0], "active_count": numbers[1]},
        "operators": jsonable_encoder(operators),
        "acd_queued": db.scalar(select(func.count()).select_from(QueueEntry).where(
            QueueEntry.tenant_id == p.tenant_id, QueueEntry.status == "waiting",
            True if p.role == "admin" else QueueEntry.operator_id.in_(operator_ids(p)),
        )),
        "live_calls": config.live_calls_enabled and config.telephony_tenant_id == p.tenant_id,
        "timezone": db.get(Tenant, p.tenant_id).timezone,
        "scope": "organization" if p.role == "admin" else "personal",
    }


@router.get("/reports")
def reports(
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    p=Depends(principal), db=Depends(session),
):
    start_d, end_d, timezone, start, end = _period(db, p, from_date, to_date)
    rows = legacy_calls_query(p)
    period = select(rows).where(rows.c.started_at >= start, rows.c.started_at < end).subquery()
    n, ok, dur = db.execute(select(
        func.count(), func.count().filter(period.c.result.in_(_SUCCESS)),
        func.coalesce(func.sum(period.c.duration_sec), 0),
    ).select_from(period)).one()
    result_rows = db.execute(
        select(period.c.result, func.count().label("c"))
        .group_by(period.c.result).order_by(func.count().desc())
    ).all()
    by_campaign = db.execute(select(
        period.c.campaign_id, period.c.camp_name.label("name"), func.count().label("n"),
        func.count().filter(period.c.result.in_(_SUCCESS)).label("ok"),
        func.count().filter(period.c.status == "failed").label("bad"),
        func.sum(period.c.duration_sec).label("dur"),
    ).group_by(period.c.campaign_id, period.c.camp_name).order_by(func.count().desc()).limit(25)).all()
    by_number = db.execute(select(
        period.c.caller_id, func.count().label("n"),
        func.count().filter(period.c.result.in_(_SUCCESS)).label("ok"),
    ).group_by(period.c.caller_id).order_by(func.count().desc()).limit(25)).all()
    custom = bool(from_date or to_date)
    trend_start = start_d if custom else start_d - timedelta(days=6)
    trend_query_start = datetime.combine(trend_start, time.min, timezone)
    day = cast(func.timezone(str(timezone), rows.c.started_at), __import__("sqlalchemy").Date)
    day_counts = {
        d: (count, success) for d, count, success in db.execute(select(
            day.label("day"), func.count(), func.count().filter(rows.c.result.in_(_SUCCESS)),
        ).where(rows.c.started_at >= trend_query_start, rows.c.started_at < end).group_by(day))
    }
    step = 7 if custom and (end_d - start_d).days >= 31 else 1
    trend = []
    cursor = trend_start
    while cursor <= end_d:
        chunk_end = min(end_d, cursor + timedelta(days=step - 1))
        days = [cursor + timedelta(days=i) for i in range((chunk_end - cursor).days + 1)]
        trend.append({
            "date": cursor.isoformat(),
            "label": cursor.strftime("%d.%m") if step == 1 else
            f"{cursor:%d.%m}–{chunk_end:%d.%m}",
            "n": sum(day_counts.get(d, (0, 0))[0] for d in days),
            "ok": sum(day_counts.get(d, (0, 0))[1] for d in days),
        })
        cursor = chunk_end + timedelta(days=1)
    return jsonable_encoder({
        "ok": True,
        "period": {"from": start_d, "to": end_d, "custom": custom,
                   "label": f"{start_d} – {end_d}" if custom else "сегодня"},
        "today": {"n": n, "ok": ok, "ok_rate": round(100 * ok / n, 1) if n else 0,
                  "avg_dur": round(float(dur) / n, 1) if n else 0},
        "by_result": [dict(r._mapping) for r in result_rows],
        "by_campaign": [dict(r._mapping) for r in by_campaign],
        "by_number": [dict(r._mapping) for r in by_number], "trend": trend,
    })


def _analytics_result(rows):
    return case((rows.c.network_answered.is_(True), "reached"),
                (rows.c.network_answered.is_(False), "not_reached"), else_="unknown")


def _analytics_direction(rows):
    return func.lower(func.coalesce(func.nullif(rows.c.direction, ""), "out"))


def _analytics_period(
    rows, p, start, end, *, direction="", route="", result_filter="", number="",
    operator_id=None, campaign_id=None, pool_number="", answer_type="",
):
    query = filtered_calls(rows, p, direction=direction, route=route, result_filter=result_filter,
                           number=number, operator_id=operator_id, campaign_id=campaign_id,
                           pool_number=pool_number, answer_type=answer_type)
    query = query.where(rows.c.started_at >= start, rows.c.started_at < end)
    return query.subquery("analytics_period")


def _analytics_summary(db, period):
    direction = _analytics_direction(period)
    success = period.c.network_answered.is_(True)
    missed = (direction == "in") & period.c.network_answered.is_(False)
    unique_phone = func.nullif(period.c.contact_phone, "")
    incoming_phone = case((direction == "in", unique_phone))
    missed_phone = case((missed, unique_phone))
    (total, successful, missed_count, duration, unique_numbers, incoming, unique_incoming,
     unique_missed, outgoing, not_reached, connected, internal) = db.execute(
        select(
            func.count(),
            func.count().filter(success),
            func.count().filter(missed),
            func.coalesce(func.sum(period.c.duration_sec), 0),
            func.count(func.distinct(unique_phone)),
            func.count().filter(direction == "in"),
            func.count(func.distinct(incoming_phone)),
            func.count(func.distinct(missed_phone)),
            func.count().filter(direction == "out"),
            func.count().filter(period.c.network_answered.is_(False)),
            func.count().filter(period.c.operator_connected.is_(True)),
            func.count().filter(direction == "internal"),
        ).select_from(period)
    ).one()
    total = int(total or 0)
    successful = int(successful or 0)
    missed_count = int(missed_count or 0)
    duration = int(duration or 0)
    unique_numbers = int(unique_numbers or 0)
    incoming = int(incoming or 0)
    unique_incoming = int(unique_incoming or 0)
    unique_missed = int(unique_missed or 0)
    outgoing, not_reached, connected = int(outgoing or 0), int(not_reached or 0), int(connected or 0)
    return {
        "total": total,
        "successful": successful,
        "missed": missed_count,
        "pending": max(0, total - successful - not_reached),
        "not_reached": not_reached,
        "network_answers": successful,
        "operator_connections": connected,
        "network_answer_rate": round(100 * successful / total, 1) if total else 0,
        "connection_rate": round(100 * connected / total, 1) if total else 0,
        "incoming": incoming,
        "outgoing": outgoing,
        "internal": int(internal or 0),
        "duration_seconds": duration,
        "duration_minutes": round(duration / 60, 1),
        "average_duration_seconds": round(duration / total, 1) if total else 0,
        "answer_rate": round(100 * successful / total, 1) if total else 0,
        "unique_numbers": unique_numbers,
        "unique_incoming": unique_incoming,
        "unique_missed": unique_missed,
    }


def _analytics_delta(current, previous):
    keys = ("total", "successful", "missed", "duration_seconds", "unique_numbers", "answer_rate")
    result = {}
    for key in keys:
        old, new = float(previous.get(key) or 0), float(current.get(key) or 0)
        result[key] = round((new - old) / old * 100, 1) if old else (100.0 if new else 0.0)
    return result


def _amd_metrics(item, minimum, network_answers=None):
    determined = item["amd_humans"] + item["amd_robots"]
    checked = determined + item["amd_unknown"]
    answers = item.get("network_answers", 0) if network_answers is None else network_answers
    item.update(amd_determined=determined, amd_checked=checked,
                amd_robot_share=round(100 * item["amd_robots"] / determined, 1) if determined else None,
                amd_coverage=round(100 * checked / answers, 1) if answers else None,
                amd_eligible=determined >= minimum)


@router.get("/analytics")
def analytics(
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    direction: str = Query("", pattern="^(|in|out|internal|missed)$"),
    route: str = Query("", max_length=32),
    result_filter: str = Query("", alias="result", max_length=120),
    number: str = Query("", max_length=32),
    operator_id: UUID | None = Query(None),
    campaign_id: UUID | None = Query(None),
    pool_number: str = Query("", max_length=32),
    min_attempts: int = Query(10, ge=1, le=100000),
    answer_type: str = Query("", pattern=r"^(|human|robot|unknown|not_checked|checking)$"),
    p=Depends(principal), db=Depends(session),
):
    """MegaFon-style tenant analytics over every normalized ATS call source."""
    start_d, end_d, timezone, start, end = _period(db, p, from_date, to_date)
    rows = legacy_calls_query(p)
    period = _analytics_period(
        rows, p, start, end, direction=direction, route=route, result_filter=result_filter.lower(),
        number=number, operator_id=operator_id, campaign_id=campaign_id, pool_number=pool_number, answer_type=answer_type,
    )
    local_started = func.timezone(str(timezone), period.c.started_at)
    result = _analytics_result(period)
    direction_expr = _analytics_direction(period)
    success = period.c.network_answered.is_(True)
    missed = (direction_expr == "in") & period.c.network_answered.is_(False)
    month_expr = cast(func.date_trunc("month", local_started), Date)
    day_expr = cast(local_started, Date)

    summary = _analytics_summary(db, period)
    span_days = (end_d - start_d).days + 1
    previous_end_d = start_d - timedelta(days=1)
    previous_start_d = previous_end_d - timedelta(days=span_days - 1)
    previous_period = _analytics_period(
        rows, p,
        datetime.combine(previous_start_d, time.min, timezone),
        datetime.combine(previous_end_d + timedelta(days=1), time.min, timezone),
        direction=direction, route=route, result_filter=result_filter.lower(),
        number=number, operator_id=operator_id, campaign_id=campaign_id, pool_number=pool_number, answer_type=answer_type,
    )
    previous = _analytics_summary(db, previous_period)

    direction_rows = db.execute(
        select(
            direction_expr.label("direction"),
            func.count().label("calls"),
            func.count().filter(success).label("successful"),
            func.count().filter(missed).label("missed"),
            func.count().filter(direction_expr == "in").label("incoming"),
            func.count().filter(direction_expr == "out").label("outgoing"),
            func.coalesce(func.sum(period.c.duration_sec), 0).label("duration_seconds"),
        ).select_from(period).group_by(direction_expr).order_by(func.count().desc())
    ).all()
    direction_map = {str(row.direction): dict(row._mapping) for row in direction_rows}
    direction_rows_json = [
        direction_map.get(key, {
            "direction": key, "calls": 0, "successful": 0, "missed": 0,
            "incoming": 0, "outgoing": 0, "duration_seconds": 0,
        })
        for key in ("in", "out", "internal")
    ]

    result_rows = db.execute(
        select(result.label("result"), func.count().label("calls"),
               func.coalesce(func.sum(period.c.duration_sec), 0).label("duration_seconds"))
        .select_from(period).group_by(result).order_by(func.count().desc())
    ).all()
    month_rows = db.execute(
        select(
            month_expr.label("month"), func.count().label("calls"),
            func.count().filter(success).label("successful"), func.count().filter(missed).label("missed"),
            func.count().filter(direction_expr == "in").label("incoming"),
            func.count().filter(direction_expr == "out").label("outgoing"),
            func.coalesce(func.sum(period.c.duration_sec), 0).label("duration_seconds"),
        ).select_from(period).group_by(month_expr).order_by(month_expr)
    ).all()
    month_map = {str(row.month)[:7]: dict(row._mapping) for row in month_rows}
    months = []
    cursor = date(start_d.year, start_d.month, 1)
    while cursor <= end_d:
        key = cursor.strftime("%Y-%m")
        row = month_map.get(key, {"month": cursor, "calls": 0, "successful": 0, "missed": 0,
                                  "incoming": 0, "outgoing": 0, "duration_seconds": 0})
        row["month"] = key
        row["minutes"] = round(float(row.get("duration_seconds") or 0) / 60, 1)
        months.append(row)
        cursor = date(cursor.year + (cursor.month == 12), 1 if cursor.month == 12 else cursor.month + 1, 1)

    day_rows = db.execute(
        select(
            day_expr.label("day"), func.count().label("calls"),
            func.count().filter(success).label("successful"), func.count().filter(missed).label("missed"),
            func.count().filter(direction_expr == "in").label("incoming"),
            func.count().filter(direction_expr == "out").label("outgoing"),
            func.coalesce(func.sum(period.c.duration_sec), 0).label("duration_seconds"),
        ).select_from(period).group_by(day_expr).order_by(day_expr)
    ).all()
    day_map = {str(row.day): dict(row._mapping) for row in day_rows}
    days = []
    for index in range(span_days):
        day = start_d + timedelta(days=index)
        row = day_map.get(day.isoformat(), {"day": day, "calls": 0, "successful": 0,
                                             "missed": 0, "incoming": 0, "outgoing": 0,
                                             "duration_seconds": 0})
        row["day"] = day.isoformat()
        row["minutes"] = round(float(row.get("duration_seconds") or 0) / 60, 1)
        days.append(row)

    outgoing_dialed = (direction_expr == "out") & period.c.customer_dialed.is_(True)
    number_query = (
        select(
            CallerNumber.id, CallerNumber.phone.label("number"), CallerNumber.label,
            CallerNumber.enabled, CallerNumber.quarantined,
            func.count(period.c.id).label("calls"),
            func.count(period.c.id).filter(outgoing_dialed).label("outgoing_attempts"),
            func.count(period.c.id).filter(outgoing_dialed & success).label("network_answers"),
            func.count(period.c.id).filter(outgoing_dialed & period.c.network_answered.is_(False)).label("no_answers"),
            func.count(period.c.id).filter(outgoing_dialed & period.c.network_answered.is_(None)).label("unknown_outcomes"),
            func.count(period.c.id).filter(outgoing_dialed & period.c.operator_connected.is_(True)).label("operator_connections"),
            func.count(period.c.id).filter(outgoing_dialed & (period.c.amd_status == "HUMAN")).label("amd_humans"),
            func.count(period.c.id).filter(outgoing_dialed & (period.c.amd_status == "MACHINE")).label("amd_robots"),
            func.count(period.c.id).filter(outgoing_dialed & (_answer_type(period) == "unknown")).label("amd_unknown"),
            func.count(period.c.id).filter(outgoing_dialed & (_answer_type(period) == "checking")).label("amd_checking"),
            func.count(period.c.id).filter(direction_expr == "in").label("incoming"),
            func.count(period.c.id).filter(missed).label("missed"),
            func.coalesce(func.sum(period.c.duration_sec), 0).label("duration_seconds"),
        ).select_from(CallerNumber).outerjoin(period,
            (canonical_number(CallerNumber.phone) == canonical_number(period.c.caller_id))
            & period.c.direction.in_(["in", "out"]))
        .where(CallerNumber.tenant_id == p.tenant_id)
        .group_by(CallerNumber.id, CallerNumber.phone, CallerNumber.label, CallerNumber.enabled, CallerNumber.quarantined)
    )
    if route:
        number_query = number_query.where(CallerNumber.provider == route)
    if pool_number:
        digits = "".join(c for c in pool_number if c.isdigit())
        number_query = number_query.where(canonical_number(CallerNumber.phone) == (digits[-10:] if len(digits) == 11 else digits))
    number_rows = []
    for row in db.execute(number_query):
        item = dict(row._mapping)
        attempts = item["outgoing_attempts"]
        item["answer_rate"] = round(100 * item["network_answers"] / attempts, 1) if attempts else 0
        item["connection_rate"] = round(100 * item["operator_connections"] / attempts, 1) if attempts else 0
        item["eligible_for_best"] = attempts >= min_attempts
        _amd_metrics(item, min_attempts)
        number_rows.append(item)
    number_rows.sort(key=lambda row: (not row["eligible_for_best"], -row["network_answers"] / row["outgoing_attempts"] if row["outgoing_attempts"] else 1,
                                     -row["outgoing_attempts"], row["number"]))
    eligible = [row for row in number_rows if row["eligible_for_best"]]
    best_number = eligible[0] if eligible else None
    for row in number_rows:
        row["is_best"] = best_number is not None and row["id"] == best_number["id"]
    pool_attempts = sum(row["outgoing_attempts"] for row in number_rows)
    pool_answers = sum(row["network_answers"] for row in number_rows)
    pool_connections = sum(row["operator_connections"] for row in number_rows)
    amd_pool = {key: sum(row[key] for row in number_rows)
                for key in ("amd_humans", "amd_robots", "amd_unknown", "amd_checking")}
    _amd_metrics(amd_pool, min_attempts, network_answers=pool_answers)

    hour_expr = cast(extract("hour", local_started), Integer)
    dow_expr = cast(extract("dow", local_started), Integer)
    hour_rows = db.execute(
        select(
            dow_expr.label("weekday_provider"), hour_expr.label("hour"), func.count().label("calls"),
            func.count().filter(success).label("successful"), func.count().filter(missed).label("missed"),
            func.count().filter(direction_expr == "in").label("incoming"),
            func.count().filter(direction_expr == "out").label("outgoing"),
            func.coalesce(func.sum(period.c.duration_sec), 0).label("duration_seconds"),
        ).select_from(period).group_by(dow_expr, hour_expr).order_by(dow_expr, hour_expr)
    ).all()
    heatmap = {
        (day, hour): {"weekday": day, "hour": hour, "calls": 0, "successful": 0,
                      "missed": 0, "incoming": 0, "outgoing": 0, "duration_seconds": 0}
        for day in range(7) for hour in range(24)
    }
    for row in hour_rows:
        weekday = (int(row.weekday_provider) + 6) % 7
        item = dict(row._mapping)
        item.pop("weekday_provider", None)
        item["weekday"] = weekday
        heatmap[(weekday, int(row.hour))] = item
    heatmap_rows = [heatmap[key] for key in sorted(heatmap)]
    positive = [int(item["calls"]) for item in heatmap_rows if item["calls"]]
    peak = max(heatmap_rows, key=lambda item: item["calls"]) if positive else None
    weekday_totals = [sum(item["calls"] for item in heatmap_rows if item["weekday"] == day) for day in range(7)]
    hour_totals = [sum(item["calls"] for item in heatmap_rows if item["hour"] == hour) for hour in range(24)]

    employee_rows = []
    # CRM snapshots and the local profile can name the same operator differently.
    # Aggregate by stable identity; keep the latest Cyrillic label when available.
    employee_name = func.array_agg(aggregate_order_by(
        func.nullif(func.trim(period.c.operator_name), ""),
        case((period.c.operator_name.op("~")("[А-Яа-яЁё]"), 2),
             (func.trim(period.c.operator_name) != "", 1), else_=0).desc(),
        period.c.started_at.desc(), period.c.id.desc(),
    ))[1]
    employee_query = select(
        period.c.operator_id.label("id"), employee_name.label("name"),
        func.count().label("calls"), func.count().filter(success).label("successful"),
        func.count().filter(success & (direction_expr == "in")).label("incoming_successful"),
        func.count().filter(success & (direction_expr == "out")).label("outgoing_successful"),
        func.coalesce(func.sum(period.c.duration_sec), 0).label("duration_seconds"),
    ).where(period.c.operator_id != "").group_by(period.c.operator_id).order_by(func.count().desc(), period.c.operator_id)
    for rank, row in enumerate(db.execute(employee_query), 1):
        count, seconds = int(row.calls), int(row.duration_seconds)
        employee_rows.append({
            "rank": rank, "id": row.id, "name": row.name or "Без имени", "extension": "—",
            "calls": count, "total_successful": int(row.successful),
            "incoming_successful": int(row.incoming_successful), "outgoing_successful": int(row.outgoing_successful),
            "calls_per_day": round(count / span_days, 1), "calls_per_hour": round(count / (span_days * 24), 2),
            "duration_seconds": seconds, "average_duration_seconds": round(seconds / count, 1) if count else 0,
            "load_percent": round(100 * seconds / (span_days * 8 * 3600), 1),
        })
    average_calls = round(sum(row["calls"] for row in employee_rows) / len(employee_rows), 1) if employee_rows else 0
    for row in employee_rows:
        row["above_average"] = row["calls"] > average_calls
    average_employee = {
        "name": "Средний сотрудник", "calls": round(average_calls),
        "total_successful": round(sum(row["total_successful"] for row in employee_rows) / len(employee_rows)) if employee_rows else 0,
        "incoming_successful": round(sum(row["incoming_successful"] for row in employee_rows) / len(employee_rows)) if employee_rows else 0,
        "outgoing_successful": round(sum(row["outgoing_successful"] for row in employee_rows) / len(employee_rows)) if employee_rows else 0,
        "calls_per_day": round(sum(row["calls_per_day"] for row in employee_rows) / len(employee_rows), 1) if employee_rows else 0,
        "calls_per_hour": round(sum(row["calls_per_hour"] for row in employee_rows) / len(employee_rows), 2) if employee_rows else 0,
        "load_percent": round(sum(row["load_percent"] for row in employee_rows) / len(employee_rows), 1) if employee_rows else 0,
    }

    return jsonable_encoder({
        "ok": True,
        "period": {"from": start_d, "to": end_d, "days": span_days, "timezone": str(timezone)},
        "filters": {"direction": direction, "route": route, "result": result_filter, "number": number,
                    "operator_id": operator_id, "campaign_id": campaign_id, "pool_number": pool_number, "min_attempts": min_attempts,
                    "answer_type": answer_type},
        "summary": summary,
        "previous": {"period": {"from": previous_start_d, "to": previous_end_d}, "summary": previous,
                      "delta_percent": _analytics_delta(summary, previous)},
        "by_month": months,
        "by_direction": direction_rows_json,
        "by_direction_month": [dict(row._mapping) for row in db.execute(
            select(direction_expr.label("direction"), month_expr.label("month"), func.count().label("calls"),
                   func.coalesce(func.sum(period.c.duration_sec), 0).label("duration_seconds"))
            .select_from(period).group_by(direction_expr, month_expr).order_by(month_expr, direction_expr)
        ).all()],
        "by_result": [dict(row._mapping) for row in result_rows],
        "by_number": number_rows,
        "amd2_quality": comparison(db, period),
        "best_number": best_number,
        "pool_summary": {"numbers": len(number_rows), "outgoing_attempts": pool_attempts,
                         "network_answers": pool_answers, "operator_connections": pool_connections,
                         "answer_rate": round(100 * pool_answers / pool_attempts, 1) if pool_attempts else 0,
                         "connection_rate": round(100 * pool_connections / pool_attempts, 1) if pool_attempts else 0,
                         "min_attempts": min_attempts, **amd_pool},
        "by_day": days,
        "by_hour": heatmap_rows,
        "hour_summary": {"weekday_totals": weekday_totals, "hour_totals": hour_totals,
                         "max": max(positive, default=0), "min_positive": min(positive, default=0),
                         "peak": peak},
        "by_employee": employee_rows,
        "employee_average": average_employee,
    })


@router.get("/export/analytics.csv")
@router.get("/export/analytics.xlsx")
def export_analytics(
    request: Request,
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    direction: str = Query("", pattern="^(|in|out|internal|missed)$"),
    route: str = Query("", max_length=32),
    result_filter: str = Query("", alias="result", max_length=120),
    number: str = Query("", max_length=32),
    operator_id: UUID | None = Query(None), campaign_id: UUID | None = Query(None),
    pool_number: str = Query("", max_length=32), min_attempts: int = Query(10, ge=1, le=100000),
    answer_type: str = Query("", pattern=r"^(|human|robot|unknown|not_checked|checking)$"),
    p=Depends(principal), db=Depends(session),
):
    report = analytics(
        from_date=from_date, to_date=to_date, direction=direction, route=route, result_filter=result_filter,
        number=number, operator_id=operator_id, campaign_id=campaign_id, pool_number=pool_number,
        min_attempts=min_attempts, answer_type=answer_type, p=p, db=db,
    )
    sections = [
        ("По месяцам", ["month", "calls", "successful", "missed", "incoming", "outgoing", "minutes"], report["by_month"]),
        ("По направлениям", ["direction", "calls", "successful", "missed", "duration_seconds"], report["by_direction"]),
        ("Рейтинг сотрудников", ["rank", "name", "extension", "calls", "total_successful", "calls_per_day", "calls_per_hour", "load_percent"], report["by_employee"]),
        ("Номера пула", ["number", "outgoing_attempts", "network_answers", "answer_rate", "operator_connections", "connection_rate", "no_answers", "unknown_outcomes", "incoming", "missed", "eligible_for_best", "is_best", "amd_checked", "amd_humans", "amd_robots", "amd_unknown", "amd_checking", "amd_robot_share", "amd_coverage", "amd_eligible"], report["by_number"]),
        ("Нагрузка по часам", ["weekday", "hour", "calls", "incoming", "outgoing", "successful", "missed"], report["by_hour"]),
    ]
    quality = report["amd2_quality"]
    if quality["requested"] or quality["offline"]:
        sections.append(("Сравнение AMD", ["model", "paired", "correct", "missed_human", "false_human",
                                           "abstained", "coverage", "accuracy"], quality["models"]))
    if request.url.path.endswith(".xlsx"):
        sheets = [(title, headers, [[item.get(key, "") for key in headers] for item in items])
                  for title, headers, items in sections]
        content = xlsx_document(sheets)
        audit(db, p, "export.analytics.xlsx")
        db.commit()
        return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="analytics.xlsx"'})
    csv_rows = []
    for title, headers, items in sections:
        csv_rows.append([title] + headers)
        csv_rows.extend([[title] + [item.get(key, "") for key in headers] for item in items])
        csv_rows.append([])
    width = max(len(headers) + 1 for _, headers, _ in sections)
    content = csv_document(["section"] + [f"value_{i}" for i in range(1, width)],
                           (row + [""] * (width - len(row)) for row in csv_rows))
    audit(db, p, "export.analytics.csv")
    db.commit()
    return Response(content, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="analytics.csv"'})


class CallsExportFilter(CallsFilter):
    include_amd2: bool = False


@router.get("/export/calls.csv")
@router.get("/export/calls.xlsx")
def export_calls(request: Request, data: Annotated[CallsExportFilter, Query()], p=Depends(principal), db=Depends(session)):
    rows = legacy_calls_query(p)
    extra = _SHADOW_FIELDS if data.include_amd2 else ()
    filters = data.model_dump(exclude={"limit", "offset", "include_amd2"})
    query = filtered_calls(rows, p, db=db, **filters)
    count = db.scalar(select(func.count()).select_from(query.subquery()))
    if count > 100000:
        raise Problem(413, "export_limit_narrow_filters")
    query = query.order_by(rows.c.started_at.desc(), rows.c.id)
    headers = ["id", "started_at", "ended_at", "name", "phone", "caller_id", "campaign_id",
               "direction", "result", "detail", "duration_sec", "recording", "operator_name",
               "outcome", "network_answered", "operator_connected", "answer_type", "amd_status", "amd_cause", "amd_started_at", "amd_finished_at", *extra]
    values = ([str(r.id), r.started_at, r.ended_at or "", r.contact_name, r.contact_phone, r.caller_id,
               r.campaign_id or 0, r.direction, r.result, r.detail, int(r.duration_sec or 0), r.recording, r.operator_name,
               "reached" if r.network_answered is True else "not_reached" if r.network_answered is False else "unknown",
               r.network_answered, r.operator_connected, amd_answer_type(r.amd_status, r.status in {"completed", "failed"}), r.amd_status, r.amd_cause,
               r.amd_started_at or "", r.amd_finished_at or "", *(getattr(r, key) for key in extra)]
              for r in db.execute(query.execution_options(yield_per=1000)))
    excel = request.url.path.endswith(".xlsx")
    content = xlsx_document([("Журнал звонков", headers, values)]) if excel else csv_document(headers, values)
    extension = "xlsx" if excel else "csv"
    audit(db, p, f"export.calls.{extension}")
    db.commit()
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" if excel else "text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="calls.{extension}"'})


def _event_category(action):
    return case(
        (action.like("user.%"), "auth"),
        (action.like("number.%"), "settings"),
        (action.like("template.%"), "campaign"),
        (action.like("list.%"), "contact"),
        (action.like("queue.%"), "operator"),
        (action.like("diagnostic.%"), "integration"),
        (action.like("directory.%"), "integration"),
        (action.like("job.%"), "integration"),
        else_=func.split_part(action, ".", 1),
    )


def _logs_query(p):
    success = select(
        Audit.id.label("id"), literal("audit").label("source"),
        Audit.created_at.label("created"), func.coalesce(User.login, "").label("actor_login"),
        func.coalesce(User.role, "").label("actor_role"),
        _event_category(Audit.action).label("event_type"), Audit.action.label("action"),
        func.split_part(Audit.action, ".", 1).label("entity_type"),
        cast(Audit.entity_id, String).label("entity_id"),
        literal("success").label("status"), literal("").label("error_code"),
        literal("").label("path"), literal("").label("method"),
        literal("").label("request_id"), literal(None).cast(String).label("http_status"),
    ).outerjoin(User, (User.id == Audit.actor_id) & (User.tenant_id == Audit.tenant_id)).where(
        Audit.tenant_id == p.tenant_id
    )
    runtime = select(
        RuntimeLog.id, literal("runtime"), RuntimeLog.created_at, literal(""), literal(""),
        case((RuntimeLog.component == "api", "auth"), else_="integration"),
        RuntimeLog.code, RuntimeLog.component, cast(RuntimeLog.entity_id, String),
        case((RuntimeLog.level.in_(["ERROR", "WARNING"]), "failure"), else_="success"),
        case((RuntimeLog.level.in_(["ERROR", "WARNING"]), RuntimeLog.code), else_=""),
        RuntimeLog.path, RuntimeLog.method, cast(RuntimeLog.request_id, String),
        cast(RuntimeLog.http_status, String),
    ).where(RuntimeLog.tenant_id == p.tenant_id)
    failures = select(
        Outbox.id, literal("outbox"), Outbox.available_at, literal(""), literal(""),
        literal("integration"), literal("integration.delivery_failed"), Outbox.kind,
        cast(Outbox.id, String), literal("failure"), Outbox.last_error,
        literal(""), literal(""), literal(""), literal("")
    ).where(Outbox.tenant_id == p.tenant_id, Outbox.status.in_(["dead", "unknown"]))
    return union_all(success, runtime, failures).subquery("legacy_audit")


@router.get("/audit/logs")
def audit_logs(
    q: str = Query("", max_length=120), event: str = Query("", max_length=32),
    status: str = Query("", max_length=16),
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
    p=Depends(admin), db=Depends(session),
):
    rows = _logs_query(p)
    query = select(rows)
    if q:
        query = query.where(or_(
            rows.c.action.ilike(f"%{q}%"), rows.c.actor_login.ilike(f"%{q}%"),
            rows.c.error_code.ilike(f"%{q}%"), rows.c.request_id.contains(q),
        ))
    if event:
        query = query.where(rows.c.event_type == event)
    if status:
        if status not in {"success", "failure"}:
            raise Problem(422, "invalid_log_status")
        query = query.where(rows.c.status == status)
    if from_date or to_date:
        _, _, _, start, end = _period(db, p, from_date, to_date)
        query = query.where(rows.c.created >= start, rows.c.created < end)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    logs = []
    for row in db.execute(query.order_by(rows.c.created.desc(), rows.c.id).offset(offset).limit(limit)):
        item = dict(row._mapping)
        item["id"] = f"{item['source']}:{item['id']}"
        item["details"] = {key: item[key] for key in ("request_id", "method", "http_status") if item[key]}
        logs.append(item)
    return jsonable_encoder({"ok": True, "logs": logs, "total": total, "offset": offset, "limit": limit})
