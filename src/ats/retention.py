"""Bounded tenant cleanup. Policy changes alone never delete files in an HTTP request."""

import logging
import re
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, cast, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert

from ats.config import settings
from ats.deletions import delete_contact
from ats.domain import ACTIVE
from ats.models import (
    AmoSyncItem,
    AmoSyncJob,
    AnswerDetection,
    Attempt,
    CallbackAffinity,
    CallEvent,
    CallLeg,
    Campaign,
    CampaignItem,
    Contact,
    ContactList,
    HistoricalCall,
    InboundCall,
    InboundCallback,
    Inbox,
    ListMember,
    Outbox,
    QueueEntry,
    Recording,
    RecordingShare,
    RetentionPolicy,
    RuntimeLog,
    StorageDeletion,
    Tenant,
    WidgetCall,
    now,
)

log = logging.getLogger("ats.retention")
BATCH_SIZE = 500
INTERVAL = timedelta(hours=1)


class RetentionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    contacts_days: int = Field(default=0, ge=0, le=3650)
    recordings_days: int = Field(default=0, ge=0, le=3650)
    call_history_days: int = Field(default=0, ge=0, le=3650)
    service_data_days: int = Field(default=0, ge=0, le=3650)
    callback_affinity_days: int = Field(default=7, ge=1, le=3650)


def get_policy(db, tenant_id):
    row = db.scalar(select(RetentionPolicy).where(RetentionPolicy.tenant_id == tenant_id))
    return RetentionSettings.model_validate(
        {name: getattr(row, name) for name in RetentionSettings.model_fields} if row else {}
    )


def callback_days(db, tenant_id):
    return (
        db.scalar(
            select(RetentionPolicy.callback_affinity_days).where(
                RetentionPolicy.tenant_id == tenant_id,
            )
        )
        or 7
    )


def unfinished_job(tenant_id, name, ident):
    return (
        select(Outbox.id)
        .where(
            Outbox.tenant_id == tenant_id,
            Outbox.status.not_in(["done", "dead"]),
            Outbox.payload[name].as_string() == cast(ident, String),
        )
        .exists()
    )


def pending_event(tenant_id, route, external_id, ident):
    return (
        select(Inbox.id)
        .where(
            Inbox.tenant_id == tenant_id,
            Inbox.route == route,
            Inbox.status.in_(["pending", "orphan"]),
            or_(Inbox.external_id == external_id, Inbox.external_id == cast(ident, String)),
        )
        .exists()
    )


def finished_attempt():
    return (
        Attempt.status.in_(["completed", "failed"]),
        ~unfinished_job(Attempt.tenant_id, "attempt_id", Attempt.id),
        ~pending_event(Attempt.tenant_id, Attempt.route, Attempt.external_id, Attempt.id),
        ~select(QueueEntry.id)
        .where(
            QueueEntry.tenant_id == Attempt.tenant_id,
            QueueEntry.attempt_id == Attempt.id,
            QueueEntry.status.in_(["waiting", "accepted"]),
        )
        .exists(),
        select(Campaign.id)
        .join(
            CampaignItem,
            (CampaignItem.campaign_id == Campaign.id)
            & (CampaignItem.tenant_id == Campaign.tenant_id),
        )
        .where(
            CampaignItem.id == Attempt.item_id,
            CampaignItem.tenant_id == Attempt.tenant_id,
            Campaign.status == "completed",
        )
        .exists(),
    )


def file_intent(db, tenant_id, kind, key):
    db.execute(
        insert(StorageDeletion)
        .values(
            id=uuid4(),
            tenant_id=tenant_id,
            kind=kind,
            storage_key=key,
            available_at=now(),
        )
        .on_conflict_do_nothing(index_elements=["tenant_id", "kind", "storage_key"])
    )


def asterisk_intent(db, tenant_id, attempt_id, config):
    if tenant_id == config.telephony_tenant_id:
        file_intent(db, tenant_id, "asterisk", f"{attempt_id}.wav")


def expire_recordings(db, tenant_id, cutoff, config):
    # Detached recordings remain governed by their own storage date, independently
    # of the lifetime of the journal entry. Protect calls still in use by workers.
    records = db.scalars(
        select(Recording)
        .where(
            Recording.tenant_id == tenant_id,
            Recording.created_at < cutoff,
            or_(
                Recording.attempt_id.is_(None),
                Recording.attempt_id.in_(
                    select(Attempt.id).where(Attempt.tenant_id == tenant_id, *finished_attempt())
                ),
            ),
        )
        .order_by(Recording.created_at, Recording.id)
        .limit(BATCH_SIZE)
        .with_for_update()
    ).all()
    reclaimed = 0
    for row in records:
        file_intent(db, tenant_id, "recording", row.storage_key)
        source_id = row.attempt_id or row.source_attempt_id
        if source_id:
            asterisk_intent(db, tenant_id, source_id, config)
        if row.attempt_id:
            db.execute(
                update(Attempt)
                .where(
                    Attempt.tenant_id == tenant_id,
                    Attempt.id == row.attempt_id,
                )
                .values(recording_purged_at=now())
            )
        db.execute(
            delete(RecordingShare).where(
                RecordingShare.tenant_id == tenant_id,
                RecordingShare.recording_id == row.id,
            )
        )
        reclaimed += row.size_bytes
        db.delete(row)
    db.flush()
    # Also reclaim original Asterisk WAVs that were never copied (e.g. older
    # than the attacher's recent-call window). Each call is marked only once.
    calls = db.scalars(
        select(Attempt)
        .where(
            Attempt.tenant_id == tenant_id,
            Attempt.recording_purged_at.is_(None),
            func.coalesce(Attempt.ended_at, Attempt.updated_at) < cutoff,
            *finished_attempt(),
            ~select(Recording.id)
            .where(
                Recording.tenant_id == tenant_id,
                Recording.attempt_id == Attempt.id,
            )
            .exists(),
        )
        .order_by(Attempt.created_at, Attempt.id)
        .limit(BATCH_SIZE)
        .with_for_update()
    ).all()
    for call in calls:
        asterisk_intent(db, tenant_id, call.id, config)
        call.recording_purged_at = now()
    return len(records), reclaimed, max(len(records), len(calls)) == BATCH_SIZE


def expire_history(db, tenant_id, cutoff, config):
    calls = db.scalars(
        select(Attempt)
        .where(
            Attempt.tenant_id == tenant_id,
            *finished_attempt(),
            func.coalesce(Attempt.ended_at, Attempt.updated_at) < cutoff,
        )
        .order_by(Attempt.created_at, Attempt.id)
        .limit(BATCH_SIZE)
        .with_for_update()
    ).all()
    ids, items = [row.id for row in calls], [row.item_id for row in calls]
    if ids:
        db.execute(
            update(Recording)
            .where(
                Recording.tenant_id == tenant_id,
                Recording.attempt_id.in_(ids),
            )
            .values(source_attempt_id=Recording.attempt_id, attempt_id=None)
        )
        for model in (AnswerDetection, CallLeg, CallEvent, QueueEntry):
            db.execute(delete(model).where(model.tenant_id == tenant_id, model.attempt_id.in_(ids)))
        for row in calls:
            asterisk_intent(db, tenant_id, row.id, config)
            if tenant_id == config.telephony_tenant_id:
                file_intent(db, tenant_id, "media", f"{row.id}.json")
            db.delete(row)
        db.flush()
        db.execute(
            delete(CampaignItem).where(
                CampaignItem.tenant_id == tenant_id,
                CampaignItem.id.in_(items),
                ~select(Attempt.id)
                .where(
                    Attempt.tenant_id == tenant_id,
                    Attempt.item_id == CampaignItem.id,
                )
                .exists(),
            )
        )
    inbound = db.scalars(
        select(InboundCall)
        .where(
            InboundCall.tenant_id == tenant_id,
            InboundCall.status.in_(["completed", "failed"]),
            InboundCall.updated_at < cutoff,
            ~unfinished_job(InboundCall.tenant_id, "inbound_id", InboundCall.id),
            ~pending_event(
                InboundCall.tenant_id, InboundCall.route, InboundCall.external_id, InboundCall.id
            ),
            ~select(InboundCallback.inbound_id)
            .where(
                InboundCallback.tenant_id == tenant_id,
                InboundCallback.inbound_id == InboundCall.id,
                InboundCallback.released_at.is_(None),
            )
            .exists(),
        )
        .order_by(InboundCall.created_at, InboundCall.id)
        .limit(BATCH_SIZE)
        .with_for_update()
    ).all()
    for row in inbound:
        db.delete(row)
    historical = list(
        db.scalars(
            select(HistoricalCall.id)
            .where(
                HistoricalCall.tenant_id == tenant_id,
                HistoricalCall.created_at < cutoff,
            )
            .order_by(HistoricalCall.created_at, HistoricalCall.id)
            .limit(BATCH_SIZE)
        )
    )
    if historical:
        db.execute(
            delete(HistoricalCall).where(
                HistoricalCall.tenant_id == tenant_id,
                HistoricalCall.id.in_(historical),
            )
        )
    return len(calls) + len(inbound) + len(historical), max(
        len(calls), len(inbound), len(historical)
    ) == BATCH_SIZE


def expire_contacts(db, tenant_id, cutoff):
    protected_campaign = (
        select(CampaignItem.id)
        .join(
            Campaign,
            (Campaign.id == CampaignItem.campaign_id)
            & (Campaign.tenant_id == CampaignItem.tenant_id),
        )
        .where(
            CampaignItem.tenant_id == tenant_id,
            CampaignItem.contact_id == Contact.id,
            or_(Campaign.status != "completed", CampaignItem.status.in_(["queued", "active"])),
        )
        .exists()
    )
    active_call = (
        select(Attempt.id)
        .join(
            CampaignItem,
            (CampaignItem.id == Attempt.item_id) & (CampaignItem.tenant_id == Attempt.tenant_id),
        )
        .where(
            Attempt.tenant_id == tenant_id,
            CampaignItem.contact_id == Contact.id,
            or_(
                Attempt.status.in_(ACTIVE),
                unfinished_job(Attempt.tenant_id, "attempt_id", Attempt.id),
                pending_event(Attempt.tenant_id, Attempt.route, Attempt.external_id, Attempt.id),
                select(QueueEntry.id)
                .where(
                    QueueEntry.tenant_id == tenant_id,
                    QueueEntry.attempt_id == Attempt.id,
                    QueueEntry.status.in_(["waiting", "accepted"]),
                )
                .exists(),
            ),
        )
        .exists()
    )
    sync = (
        select(AmoSyncItem.id)
        .join(
            AmoSyncJob,
            (AmoSyncJob.id == AmoSyncItem.job_id) & (AmoSyncJob.tenant_id == AmoSyncItem.tenant_id),
        )
        .where(
            AmoSyncItem.tenant_id == tenant_id,
            AmoSyncItem.contact_id == Contact.id,
            AmoSyncJob.status.in_(["preview", "queued", "running"]),
        )
        .exists()
    )
    inbound = (
        select(InboundCall.id)
        .where(
            InboundCall.tenant_id == tenant_id,
            InboundCall.contact_id == Contact.id,
            or_(
                InboundCall.status.not_in(["completed", "failed"]),
                unfinished_job(InboundCall.tenant_id, "inbound_id", InboundCall.id),
                pending_event(
                    InboundCall.tenant_id,
                    InboundCall.route,
                    InboundCall.external_id,
                    InboundCall.id,
                ),
            ),
        )
        .exists()
    )
    ids = list(
        db.scalars(
            select(Contact.id)
            .where(
                Contact.tenant_id == tenant_id,
                Contact.last_activity_at < cutoff,
                Contact.crm_sync_token.is_(None),
                ~protected_campaign,
                ~active_call,
                ~sync,
                ~inbound,
                ~unfinished_job(Contact.tenant_id, "contact_id", Contact.id),
            )
            .order_by(Contact.last_activity_at, Contact.id)
            .limit(BATCH_SIZE)
            .with_for_update(skip_locked=True)
        )
    )
    principal = SimpleNamespace(tenant_id=tenant_id, user_id=None)
    for ident in ids:
        delete_contact(db, principal, ident)
    empty_lists = list(
        db.scalars(
            select(ContactList.id)
            .where(
                ContactList.tenant_id == tenant_id,
                ContactList.created_at < cutoff,
                ~select(ListMember.id)
                .where(
                    ListMember.tenant_id == tenant_id,
                    ListMember.list_id == ContactList.id,
                )
                .exists(),
            )
            .order_by(ContactList.created_at, ContactList.id)
            .limit(BATCH_SIZE)
        )
    )
    if empty_lists:
        db.execute(
            delete(ContactList).where(
                ContactList.tenant_id == tenant_id, ContactList.id.in_(empty_lists)
            )
        )
    return len(ids), len(empty_lists), max(len(ids), len(empty_lists)) == BATCH_SIZE


def delete_batch(db, model, tenant_id, *conditions, order):
    ids = list(
        db.scalars(
            select(model.id)
            .where(model.tenant_id == tenant_id, *conditions)
            .order_by(order, model.id)
            .limit(BATCH_SIZE)
        )
    )
    if ids:
        db.execute(delete(model).where(model.tenant_id == tenant_id, model.id.in_(ids)))
    return len(ids)


def expire_service_data(db, tenant_id, cutoff):
    counts = [
        delete_batch(
            db, RuntimeLog, tenant_id, RuntimeLog.created_at < cutoff, order=RuntimeLog.created_at
        )
    ]
    active = (
        select(Attempt.id)
        .where(
            Attempt.tenant_id == tenant_id,
            Attempt.status.in_(ACTIVE),
            Attempt.route == Inbox.route,
            or_(
                Attempt.external_id == Inbox.external_id,
                cast(Attempt.id, String) == Inbox.external_id,
            ),
        )
        .exists()
    )
    counts.append(
        delete_batch(
            db,
            Inbox,
            tenant_id,
            Inbox.received_at < cutoff,
            Inbox.status.in_(["processed", "unmatched"]),
            ~active,
            order=Inbox.received_at,
        )
    )
    counts.append(
        delete_batch(
            db,
            Outbox,
            tenant_id,
            Outbox.available_at < cutoff,
            Outbox.status.in_(["done", "dead"]),
            order=Outbox.available_at,
        )
    )
    jobs = list(
        db.scalars(
            select(AmoSyncJob.id)
            .where(
                AmoSyncJob.tenant_id == tenant_id,
                AmoSyncJob.updated_at < cutoff,
                AmoSyncJob.status.in_(["completed", "failed", "cancelled"]),
                ~unfinished_job(AmoSyncJob.tenant_id, "job_id", AmoSyncJob.id),
            )
            .order_by(AmoSyncJob.updated_at, AmoSyncJob.id)
            .limit(BATCH_SIZE)
        )
    )
    if jobs:
        db.execute(
            delete(AmoSyncItem).where(
                AmoSyncItem.tenant_id == tenant_id, AmoSyncItem.job_id.in_(jobs)
            )
        )
        db.execute(
            delete(AmoSyncJob).where(AmoSyncJob.tenant_id == tenant_id, AmoSyncJob.id.in_(jobs))
        )
    counts.append(len(jobs))
    campaigns = list(
        db.scalars(
            select(Campaign.id)
            .where(
                Campaign.tenant_id == tenant_id,
                Campaign.status == "completed",
                Campaign.created_at < cutoff,
                ~unfinished_job(Campaign.tenant_id, "campaign_id", Campaign.id),
                ~select(Attempt.id)
                .join(
                    CampaignItem,
                    (CampaignItem.id == Attempt.item_id)
                    & (CampaignItem.tenant_id == Attempt.tenant_id),
                )
                .where(
                    Attempt.tenant_id == tenant_id,
                    CampaignItem.campaign_id == Campaign.id,
                )
                .exists(),
                ~select(CampaignItem.id)
                .where(
                    CampaignItem.tenant_id == tenant_id,
                    CampaignItem.campaign_id == Campaign.id,
                    CampaignItem.status.in_(["queued", "active"]),
                )
                .exists(),
                ~select(WidgetCall.id)
                .where(
                    WidgetCall.tenant_id == tenant_id,
                    WidgetCall.campaign_id == Campaign.id,
                    WidgetCall.expires_at > now(),
                )
                .exists(),
            )
            .order_by(Campaign.created_at, Campaign.id)
            .limit(BATCH_SIZE)
        )
    )
    if campaigns:
        db.execute(
            delete(WidgetCall).where(
                WidgetCall.tenant_id == tenant_id, WidgetCall.campaign_id.in_(campaigns)
            )
        )
        db.execute(
            delete(CampaignItem).where(
                CampaignItem.tenant_id == tenant_id, CampaignItem.campaign_id.in_(campaigns)
            )
        )
        db.execute(
            delete(Campaign).where(Campaign.tenant_id == tenant_id, Campaign.id.in_(campaigns))
        )
    counts.append(len(campaigns))
    return sum(counts), max(counts) == BATCH_SIZE


def cleanup_tenant(db, policy, config=None, timestamp=None):
    timestamp, config = timestamp or now(), config or settings()
    tenant_id = policy.tenant_id
    result = {
        "contacts": 0,
        "lists": 0,
        "recordings": 0,
        "recording_bytes": 0,
        "calls": 0,
        "service_data": 0,
        "more": False,
    }
    if policy.recordings_days:
        count, size, more = expire_recordings(
            db, tenant_id, timestamp - timedelta(days=policy.recordings_days), config
        )
        result.update(recordings=count, recording_bytes=size, more=more)
    # Delete contacts first so retained call history receives its snapshots.
    if policy.contacts_days:
        count, lists, more = expire_contacts(
            db, tenant_id, timestamp - timedelta(days=policy.contacts_days)
        )
        result.update(contacts=count, lists=lists, more=result["more"] or more)
    if policy.call_history_days:
        count, more = expire_history(
            db, tenant_id, timestamp - timedelta(days=policy.call_history_days), config
        )
        result.update(calls=count, more=result["more"] or more)
    if policy.service_data_days:
        count, more = expire_service_data(
            db, tenant_id, timestamp - timedelta(days=policy.service_data_days)
        )
        result.update(service_data=count, more=result["more"] or more)
    db.execute(
        delete(CallbackAffinity).where(
            CallbackAffinity.tenant_id == tenant_id,
            CallbackAffinity.expires_at <= timestamp,
        )
    )
    policy.last_run_at, policy.last_result = timestamp, result
    if any(result[name] for name in ("contacts", "lists", "recordings", "calls")):
        db.execute(text("SELECT pg_notify('ats_ui', :tenant)"), {"tenant": str(tenant_id)})
    return result


def deletion_path(row, config):
    # Jobs contain only an owned filename, never a caller-controlled path.
    if row.kind == "recording":
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,39}", row.storage_key):
            raise ValueError("unsafe_storage_key")
        root = Path(config.recordings_dir).resolve() / str(row.tenant_id)
        if root.is_symlink():
            raise ValueError("unsafe_tenant_directory")
    else:
        if row.tenant_id != config.telephony_tenant_id:
            raise ValueError("storage_tenant_mismatch")
        suffix = ".wav" if row.kind == "asterisk" else ".json"
        if str(UUID(row.storage_key.removesuffix(suffix))) + suffix != row.storage_key:
            raise ValueError("unsafe_storage_key")
        root = Path(
            config.asterisk_recordings_dir if row.kind == "asterisk" else config.media_dir
        ).resolve()
    path = root / row.storage_key
    if path.resolve().parent != root:
        raise ValueError("unsafe_storage_path")
    return path


def delete_files(factory, config=None):
    config = config or settings()
    deleted = 0
    with factory.begin() as db:
        jobs = db.scalars(
            select(StorageDeletion)
            .where(StorageDeletion.available_at <= now())
            .order_by(StorageDeletion.available_at, StorageDeletion.id)
            .limit(BATCH_SIZE)
            .with_for_update(skip_locked=True)
        ).all()
        for row in jobs:
            try:
                deletion_path(row, config).unlink(missing_ok=True)
            except (OSError, ValueError) as exc:
                row.attempts += 1
                row.last_error = type(exc).__name__
                row.available_at = now() + timedelta(hours=1)
                log.warning(
                    "storage_delete_failed tenant=%s kind=%s error=%s",
                    row.tenant_id,
                    row.kind,
                    row.last_error,
                )
            else:
                db.delete(row)
                deleted += 1
    return deleted


def run_due(factory, config=None):
    config = config or settings()
    with factory() as db:
        tenants = list(db.scalars(select(RetentionPolicy.tenant_id)))
    for tenant_id in tenants:
        try:
            with factory.begin() as db:
                # All call scheduling and settings writes take this same tenant
                # lock. Skip busy tenants; never race cleanup against a new call.
                if not db.scalar(
                    select(Tenant.id)
                    .where(Tenant.id == tenant_id)
                    .with_for_update(skip_locked=True)
                ):
                    continue
                policy = db.scalar(
                    select(RetentionPolicy)
                    .where(RetentionPolicy.tenant_id == tenant_id)
                    .with_for_update()
                )
                interval = timedelta(minutes=1) if policy.last_result.get("more") else INTERVAL
                if policy.last_run_at and policy.last_run_at + interval > now():
                    continue
                cleanup_tenant(db, policy, config)
        except Exception as exc:
            log.exception("tenant_cleanup_failed tenant=%s", tenant_id)
            with factory.begin() as db:
                policy = db.scalar(
                    select(RetentionPolicy)
                    .where(RetentionPolicy.tenant_id == tenant_id)
                    .with_for_update()
                )
                policy.last_run_at, policy.last_result = now(), {"error": type(exc).__name__}
    delete_files(factory, config)
