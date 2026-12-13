from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120))
    max_channels: Mapped[int] = mapped_column(default=3)
    daily_limit: Mapped[int] = mapped_column(default=30)
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Moscow")
    __table_args__ = (CheckConstraint("max_channels BETWEEN 1 AND 100"),)


class Owned:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), index=True)


class User(Owned, Base):
    __tablename__ = "users"
    login: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(512))
    role: Mapped[str] = mapped_column(String(20), default="admin")
    active: Mapped[bool] = mapped_column(default=True)
    archived: Mapped[bool] = mapped_column(default=False, server_default="false")
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "login"),
        CheckConstraint("role IN ('admin','operator','viewer')"),
    )


class LoginBucket(Base):
    __tablename__ = "login_buckets"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    count: Mapped[int] = mapped_column(default=0)
    reset_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Session(Owned, Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[UUID]
    csrf_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "user_id"], ["users.tenant_id", "users.id"]),
    )


class Contact(Owned, Base):
    __tablename__ = "contacts"
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(16))
    consent: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_source: Mapped[str] = mapped_column(String(256), default="")
    blocked: Mapped[bool] = mapped_column(default=False)
    crm_contact_id: Mapped[int | None] = mapped_column(Integer)
    crm_context: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, onupdate=now, server_default=func.now()
    )
    group: Mapped[str] = mapped_column(String(120), default="", server_default="")
    email: Mapped[str] = mapped_column(String(254), default="", server_default="")
    notes: Mapped[str] = mapped_column(Text, default="", server_default="")
    source: Mapped[str] = mapped_column(String(64), default="manual", server_default="manual")
    tags: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    archived: Mapped[bool] = mapped_column(default=False, server_default="false")
    crm_sync_state: Mapped[str] = mapped_column(String(20), default="idle", server_default="idle")
    crm_sync_token: Mapped[UUID | None]
    crm_sync_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("tenant_id", "phone"),
        UniqueConstraint("tenant_id", "id"),
        Index("ix_contacts_tenant_group", "tenant_id", "group"),
        Index("ix_contacts_retention", "tenant_id", "last_activity_at"),
    )


class Campaign(Owned, Base):
    __tablename__ = "campaigns"
    name: Mapped[str] = mapped_column(String(120))
    route: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    max_channels: Mapped[int] = mapped_column(default=1)
    window_start: Mapped[int] = mapped_column(default=9)
    window_end: Mapped[int] = mapped_column(default=18)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    archived: Mapped[bool] = mapped_column(default=False, server_default="false")
    template_id: Mapped[UUID | None]
    mode: Mapped[str] = mapped_column(String(20), default="message", server_default="message")
    connect_on_qualify: Mapped[bool] = mapped_column(default=True, server_default="true")
    weekdays: Mapped[list] = mapped_column(
        JSON, default=lambda: list(range(7)), server_default="[0,1,2,3,4,5,6]"
    )
    retry_max: Mapped[int] = mapped_column(default=0, server_default="0")
    retry_delay_minutes: Mapped[int] = mapped_column(default=30, server_default="30")
    scenario: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    retry_map: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    schedule: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "idempotency_key"),
        ForeignKeyConstraint(
            ["tenant_id", "template_id"],
            ["templates.tenant_id", "templates.id"],
            name="fk_campaign_template",
        ),
        CheckConstraint("status IN ('draft','running','paused','completed')"),
        CheckConstraint("route IN ('multicom_ami','megafon_vats')"),
        CheckConstraint("max_channels BETWEEN 1 AND 100"),
        CheckConstraint("window_start >= 0 AND window_start < window_end AND window_end <= 24"),
    )


class CampaignItem(Owned, Base):
    __tablename__ = "campaign_items"
    campaign_id: Mapped[UUID]
    contact_id: Mapped[UUID | None]
    status: Mapped[str] = mapped_column(String(24), default="queued")
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, server_default=func.now()
    )
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("campaign_id", "contact_id"),
        ForeignKeyConstraint(["tenant_id", "campaign_id"], ["campaigns.tenant_id", "campaigns.id"]),
        ForeignKeyConstraint(["tenant_id", "contact_id"], ["contacts.tenant_id", "contacts.id"]),
        Index("ix_items_queue", "tenant_id", "campaign_id", "status"),
    )


class Attempt(Owned, Base):
    __tablename__ = "call_attempts"
    item_id: Mapped[UUID]
    route: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24), default="prepared")
    external_id: Mapped[str | None] = mapped_column(String(120))
    reason: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    ordinal: Mapped[int] = mapped_column(default=1, server_default="1")
    caller_number: Mapped[str] = mapped_column(String(16), default="", server_default="")
    channel: Mapped[str] = mapped_column(String(160), default="", server_default="")
    phone: Mapped[str] = mapped_column(String(16), default="", server_default="")
    contact_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[str] = mapped_column(String(120), default="", server_default="")
    agent_result: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    hidden_from_journal: Mapped[bool] = mapped_column(default=False, server_default="false")
    call_flow: Mapped[str] = mapped_column(String(24), default="standard", server_default="standard")
    channel_units: Mapped[int] = mapped_column(default=1, server_default="1")
    manager_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bridged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bridge_ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pending_terminal: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    route_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    recording_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("item_id", "ordinal", name="uq_attempt_item_ordinal"),
        UniqueConstraint("tenant_id", "route", "external_id"),
        ForeignKeyConstraint(
            ["tenant_id", "item_id"], ["campaign_items.tenant_id", "campaign_items.id"]
        ),
        CheckConstraint(
            "status IN ('prepared','dispatching','accepted','answered','completed','failed','unknown')"
        ),
        CheckConstraint("channel_units BETWEEN 1 AND 2", name="ck_attempt_channel_units"),
        Index("ix_attempts_active", "tenant_id", "status", "created_at"),
        Index("ix_attempts_caller_day", "tenant_id", "caller_number", "created_at"),
        Index("ix_attempts_analytics_period", "tenant_id", "created_at", "route"),
    )


class AnswerDetection(Base):
    __tablename__ = "answer_detections"
    attempt_id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="scheduled", server_default="scheduled")
    cause: Mapped[str] = mapped_column(String(120), default="", server_default="")
    parameters: Mapped[dict] = mapped_column(JSON, default=dict)
    endpoint: Mapped[str] = mapped_column(String(100))
    channel: Mapped[str] = mapped_column(String(160), default="", server_default="")
    uniqueid: Mapped[str] = mapped_column(String(80), default="", server_default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "attempt_id"], ["call_attempts.tenant_id", "call_attempts.id"]),
        CheckConstraint("status IN ('scheduled','checking','HUMAN','MACHINE','NOTSURE','HANGUP','UNAVAILABLE')",
                        name="ck_answer_detection_status"),
    )


class Outbox(Owned, Base):
    __tablename__ = "outbox"
    kind: Mapped[str] = mapped_column(String(24))
    dedupe_key: Mapped[str] = mapped_column(String(160))
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(default=0)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None]
    last_error: Mapped[str] = mapped_column(String(80), default="")
    __table_args__ = (
        UniqueConstraint("tenant_id", "dedupe_key"),
        Index("ix_outbox_due", "kind", "status", "available_at"),
    )


class Inbox(Owned, Base):
    __tablename__ = "inbox"
    route: Mapped[str] = mapped_column(String(24))
    event_key: Mapped[str] = mapped_column(String(160))
    external_id: Mapped[str] = mapped_column(String(120))
    event: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (
        UniqueConstraint("tenant_id", "route", "event_key"),
        Index("ix_inbox_pending", "status", "received_at"),
    )


class Audit(Owned, Base):
    __tablename__ = "audit_log"
    actor_id: Mapped[UUID | None]
    action: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (Index("ix_audit_tenant_created", "tenant_id", "created_at"),)


class LegacyMap(Base):
    __tablename__ = "legacy_map"
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity: Mapped[str] = mapped_column(String(32), primary_key=True)
    legacy_id: Mapped[int] = mapped_column(primary_key=True)
    new_id: Mapped[UUID]


class ContactList(Owned, Base):
    __tablename__ = "contact_lists"
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("tenant_id", "id"), UniqueConstraint("tenant_id", "name"))


class ListMember(Owned, Base):
    __tablename__ = "list_members"
    list_id: Mapped[UUID]
    contact_id: Mapped[UUID]
    __table_args__ = (
        UniqueConstraint("list_id", "contact_id"),
        ForeignKeyConstraint(
            ["tenant_id", "list_id"], ["contact_lists.tenant_id", "contact_lists.id"]
        ),
        ForeignKeyConstraint(["tenant_id", "contact_id"], ["contacts.tenant_id", "contacts.id"]),
    )


class Template(Owned, Base):
    __tablename__ = "templates"
    name: Mapped[str] = mapped_column(String(120))
    text: Mapped[str] = mapped_column(Text, default="")
    scenario: Mapped[dict] = mapped_column(JSON, default=dict)
    archived: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)


class CallerNumber(Owned, Base):
    __tablename__ = "caller_numbers"
    phone: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(120), default="")
    enabled: Mapped[bool] = mapped_column(default=True)
    verified: Mapped[bool] = mapped_column(default=False)
    quarantined: Mapped[bool] = mapped_column(default=False)
    daily_limit: Mapped[int] = mapped_column(default=150)
    cooldown_seconds: Mapped[int] = mapped_column(default=60)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str] = mapped_column(String(24), default="megafon_vats", server_default="megafon_vats")
    kind: Mapped[str] = mapped_column(String(50), default="mobile", server_default="mobile")
    enabled_outgoing: Mapped[bool] = mapped_column(default=True, server_default="true")
    weight: Mapped[int] = mapped_column(default=1, server_default="1")
    carrier: Mapped[str] = mapped_column(String(120), default="", server_default="")
    provider_ref: Mapped[str] = mapped_column(String(120), default="", server_default="")
    counters_reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quota_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=func.now())
    quota_cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    quota_cooldown_seconds: Mapped[int] = mapped_column(default=3600, server_default="3600")
    __table_args__ = (UniqueConstraint("tenant_id", "phone"),)


class BlacklistEntry(Owned, Base):
    __tablename__ = "blacklist"
    phone: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("tenant_id", "phone"),)


class Operator(Owned, Base):
    __tablename__ = "operators"
    user_id: Mapped[UUID]
    name: Mapped[str] = mapped_column(String(120), default="")
    extension: Mapped[str] = mapped_column(String(20), default="")
    megafon_user: Mapped[str] = mapped_column(String(120), default="", server_default="")
    status: Mapped[str] = mapped_column(String(20), default="break")
    connection_method: Mapped[str] = mapped_column(String(16), default="sip", server_default="sip")
    mobile_phone: Mapped[str] = mapped_column(String(16), default="", server_default="")
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("user_id"),
        ForeignKeyConstraint(["tenant_id", "user_id"], ["users.tenant_id", "users.id"]),
        CheckConstraint("status IN ('free','busy','break','offline')"),
        CheckConstraint("connection_method IN ('sip','mobile')", name="ck_operator_connection_method"),
    )


class CallbackAffinity(Base):
    __tablename__ = "callback_affinity"
    tenant_id: Mapped[UUID] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(16), primary_key=True)
    last_operator_id: Mapped[UUID]
    call_flow: Mapped[str] = mapped_column(String(24))
    crm_context: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    dialed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "last_operator_id"], ["operators.tenant_id", "operators.id"],
            ondelete="CASCADE",
        ),
    )


class CallLeg(Owned, Base):
    __tablename__ = "call_legs"
    attempt_id: Mapped[UUID]
    role: Mapped[str] = mapped_column(String(16))
    phone: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(20), default="prepared", server_default="prepared")
    channel: Mapped[str] = mapped_column(String(160), default="", server_default="")
    uniqueid: Mapped[str] = mapped_column(String(80), default="", server_default="")
    linkedid: Mapped[str] = mapped_column(String(80), default="", server_default="")
    bridge_id: Mapped[str] = mapped_column(String(80), default="", server_default="")
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    entered_bridge_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    left_bridge_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dial_status: Mapped[str] = mapped_column(String(32), default="", server_default="")
    hangup_cause: Mapped[int | None]
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "attempt_id"], ["call_attempts.tenant_id", "call_attempts.id"]
        ),
        UniqueConstraint("attempt_id", "role"),
        CheckConstraint("role IN ('operator','customer')", name="ck_call_leg_role"),
        Index("ix_call_legs_tenant_channel", "tenant_id", "channel"),
    )


class OperatorDevice(Owned, Base):
    __tablename__ = "operator_devices"
    operator_id: Mapped[UUID]
    slot: Mapped[int] = mapped_column(default=0, server_default="0")
    endpoint: Mapped[str] = mapped_column(String(80))
    username: Mapped[str] = mapped_column(String(80))
    encrypted_secret: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(default=True, server_default="true")
    agent_session_id: Mapped[UUID | None]
    agent_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    agent_registered: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "operator_id"], ["operators.tenant_id", "operators.id"]),
        UniqueConstraint("operator_id", "slot", name="uq_operator_device_slot"), UniqueConstraint("endpoint"),
        CheckConstraint("slot >= 0 AND slot < 8", name="ck_operator_device_slot"),
    )


class WidgetCall(Owned, Base):
    __tablename__ = "widget_calls"
    operator_id: Mapped[UUID | None]
    initiator_user_id: Mapped[UUID | None]
    browser_session_id: Mapped[UUID | None]
    campaign_id: Mapped[UUID]
    client_request_id: Mapped[UUID]
    request_hash: Mapped[str] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(String(16))
    operator_token: Mapped[str] = mapped_column(String(64))
    crm_context: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    media_ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested: Mapped[bool] = mapped_column(default=False, server_default="false")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=func.now())
    __table_args__ = (
        UniqueConstraint("tenant_id", "operator_id", "client_request_id"),
        UniqueConstraint("tenant_id", "initiator_user_id", "client_request_id", name="uq_widget_initiator_request"),
        UniqueConstraint("campaign_id"),
        Index("ix_widget_call_token", "operator_token"),
        ForeignKeyConstraint(["tenant_id", "operator_id"], ["operators.tenant_id", "operators.id"]),
        ForeignKeyConstraint(["tenant_id", "initiator_user_id"], ["users.tenant_id", "users.id"], name="fk_widget_initiator"),
        ForeignKeyConstraint(["tenant_id", "campaign_id"], ["campaigns.tenant_id", "campaigns.id"]),
        CheckConstraint("mode IN ('forward','browser')", name="ck_widget_call_mode"),
    )


class CallEvent(Owned, Base):
    __tablename__ = "call_events"
    attempt_id: Mapped[UUID]
    event: Mapped[str] = mapped_column(String(80))
    detail: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "attempt_id"], ["call_attempts.tenant_id", "call_attempts.id"]
        ),
        Index("ix_call_events_timeline", "tenant_id", "attempt_id", "created_at"),
    )


class QueueEntry(Owned, Base):
    __tablename__ = "acd_queue"
    attempt_id: Mapped[UUID]
    operator_id: Mapped[UUID | None]
    status: Mapped[str] = mapped_column(String(20), default="waiting")
    outcome: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (
        UniqueConstraint("attempt_id"),
        ForeignKeyConstraint(
            ["tenant_id", "attempt_id"], ["call_attempts.tenant_id", "call_attempts.id"]
        ),
        ForeignKeyConstraint(["tenant_id", "operator_id"], ["operators.tenant_id", "operators.id"]),
        CheckConstraint("status IN ('waiting','accepted','completed','cancelled')"),
        Index("ix_acd_analytics_operator", "tenant_id", "operator_id", "attempt_id"),
    )


class WorkspaceSettings(Owned, Base):
    __tablename__ = "workspace_settings"
    values: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(default=1)
    __table_args__ = (UniqueConstraint("tenant_id"),)


class RetentionPolicy(Owned, Base):
    __tablename__ = "retention_policies"
    contacts_days: Mapped[int] = mapped_column(default=0, server_default="0")
    recordings_days: Mapped[int] = mapped_column(default=0, server_default="0")
    call_history_days: Mapped[int] = mapped_column(default=0, server_default="0")
    service_data_days: Mapped[int] = mapped_column(default=0, server_default="0")
    callback_affinity_days: Mapped[int] = mapped_column(default=7, server_default="7")
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_result: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    __table_args__ = (
        UniqueConstraint("tenant_id"),
        CheckConstraint("contacts_days BETWEEN 0 AND 3650"),
        CheckConstraint("recordings_days BETWEEN 0 AND 3650"),
        CheckConstraint("call_history_days BETWEEN 0 AND 3650"),
        CheckConstraint("service_data_days BETWEEN 0 AND 3650"),
        CheckConstraint("callback_affinity_days BETWEEN 1 AND 3650"),
    )


class StorageDeletion(Owned, Base):
    """Durable file cleanup intent; no foreign key to the data being removed."""

    __tablename__ = "storage_deletions"
    kind: Mapped[str] = mapped_column(String(20))
    storage_key: Mapped[str] = mapped_column(String(80))
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    last_error: Mapped[str] = mapped_column(String(80), default="", server_default="")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (
        UniqueConstraint("tenant_id", "kind", "storage_key"),
        CheckConstraint("kind IN ('recording','asterisk','media')"),
        Index("ix_storage_deletions_due", "available_at"),
    )


class ConnectionProfile(Owned, Base):
    __tablename__ = "connection_profiles"
    provider: Mapped[str] = mapped_column(String(32))
    public_values: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    encrypted_secrets: Mapped[str] = mapped_column(Text, default="", server_default="")
    revision: Mapped[int] = mapped_column(default=1, server_default="1")
    __table_args__ = (UniqueConstraint("tenant_id", "provider"),)


class AmoSyncJob(Owned, Base):
    """A preview/commit unit for an amoCRM contact synchronization."""

    __tablename__ = "amo_sync_jobs"
    status: Mapped[str] = mapped_column(String(20), default="preview", server_default="preview")
    mode: Mapped[str] = mapped_column(String(20), default="manual", server_default="manual")
    cursor: Mapped[str] = mapped_column(String(120), default="", server_default="")
    counts: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    error: Mapped[str] = mapped_column(String(120), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        CheckConstraint("status IN ('preview','queued','running','completed','failed','cancelled')"),
        CheckConstraint("mode IN ('manual','scheduled','webhook')"),
        Index("ix_amo_sync_jobs_tenant_created", "tenant_id", "created_at"),
    )


class AmoSyncItem(Owned, Base):
    __tablename__ = "amo_sync_items"
    job_id: Mapped[UUID]
    crm_contact_id: Mapped[int]
    name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    phone: Mapped[str] = mapped_column(String(16), default="", server_default="")
    email: Mapped[str] = mapped_column(String(254), default="", server_default="")
    group: Mapped[str] = mapped_column(String(120), default="", server_default="")
    source: Mapped[str] = mapped_column(String(64), default="amoCRM", server_default="amoCRM")
    action: Mapped[str] = mapped_column(String(24), default="create", server_default="create")
    selected: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    consent: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    applied: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    contact_id: Mapped[UUID | None]
    crm_context: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    error: Mapped[str] = mapped_column(String(120), default="", server_default="")
    __table_args__ = (
        UniqueConstraint("tenant_id", "job_id", "crm_contact_id"),
        ForeignKeyConstraint(["tenant_id", "job_id"], ["amo_sync_jobs.tenant_id", "amo_sync_jobs.id"]),
        ForeignKeyConstraint(["tenant_id", "contact_id"], ["contacts.tenant_id", "contacts.id"]),
        Index("ix_amo_sync_items_job", "tenant_id", "job_id"),
    )


class RuntimeLog(Owned, Base):
    __tablename__ = "runtime_logs"
    level: Mapped[str] = mapped_column(String(10))
    component: Mapped[str] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(80))
    entity_id: Mapped[UUID | None]
    request_id: Mapped[UUID | None]
    method: Mapped[str] = mapped_column(String(12), default="", server_default="")
    path: Mapped[str] = mapped_column(String(200), default="", server_default="")
    http_status: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (Index("ix_runtime_logs_tenant_created", "tenant_id", "created_at"),)


class Recording(Owned, Base):
    __tablename__ = "recordings"
    attempt_id: Mapped[UUID | None]
    source_attempt_id: Mapped[UUID | None]
    storage_key: Mapped[str] = mapped_column(String(40), unique=True)
    content_type: Mapped[str] = mapped_column(String(40))
    size_bytes: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_recording_tenant_id"),
        Index("ix_recordings_retention", "tenant_id", "created_at"),
        ForeignKeyConstraint(
            ["tenant_id", "attempt_id"], ["call_attempts.tenant_id", "call_attempts.id"]
        ),
    )


class InboundCall(Owned, Base):
    __tablename__ = "inbound_calls"
    external_id: Mapped[str] = mapped_column(String(120))
    route: Mapped[str] = mapped_column(String(24))
    phone: Mapped[str] = mapped_column(String(32))
    destination: Mapped[str] = mapped_column(String(32), default="")
    contact_id: Mapped[UUID | None]
    contact_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    crm_context: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    status: Mapped[str] = mapped_column(String(24), default="ringing")
    duration_seconds: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    hidden_from_journal: Mapped[bool] = mapped_column(default=False, server_default="false")
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_inbound_tenant_id"),
        UniqueConstraint("tenant_id", "route", "external_id"),
        ForeignKeyConstraint(["tenant_id", "contact_id"], ["contacts.tenant_id", "contacts.id"]),
        Index("ix_inbound_tenant_created", "tenant_id", "created_at"),
        Index("ix_inbound_analytics_period", "tenant_id", "created_at", "route"),
    )


class InboundCallback(Base):
    """One preferred-operator offer for the lifetime of an inbound call."""

    __tablename__ = "inbound_callbacks"
    inbound_id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    operator_id: Mapped[UUID | None]
    browser_session_id: Mapped[UUID | None]
    browser_token: Mapped[str | None] = mapped_column(String(48), unique=True)
    caller_number: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested: Mapped[bool] = mapped_column(default=False, server_default="false")
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "inbound_id"], ["inbound_calls.tenant_id", "inbound_calls.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "operator_id"], ["operators.tenant_id", "operators.id"],
        ),
        Index(
            "ix_inbound_callbacks_active", "tenant_id", "expires_at",
            postgresql_where=released_at.is_(None),
        ),
        Index("ix_inbound_callbacks_caller_usage", "tenant_id", "caller_number", "created_at"),
    )


class HistoricalCall(Owned, Base):
    __tablename__ = "historical_calls"
    contact_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(32))
    campaign_name: Mapped[str] = mapped_column(String(120), default="")
    route: Mapped[str] = mapped_column(String(32), default="legacy")
    direction: Mapped[str] = mapped_column(String(10), default="out")
    status: Mapped[str] = mapped_column(String(32))
    result: Mapped[str] = mapped_column(String(500), default="")
    duration_seconds: Mapped[int] = mapped_column(default=0)
    legacy_id: Mapped[int]
    source_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    hidden_from_journal: Mapped[bool] = mapped_column(default=False, server_default="false")
    __table_args__ = (
        UniqueConstraint("tenant_id", "source_id", "legacy_id"),
        Index("ix_history_tenant_created", "tenant_id", "created_at"),
        Index("ix_history_analytics_period", "tenant_id", "created_at", "route", "direction"),
    )


class DirectoryEntry(Owned, Base):
    __tablename__ = "provider_directory"
    provider: Mapped[str] = mapped_column(String(24))
    kind: Mapped[str] = mapped_column(String(24))
    external_id: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(32), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("tenant_id", "provider", "kind", "external_id"),)


class RecordingShare(Owned, Base):
    __tablename__ = "recording_shares"
    recording_id: Mapped[UUID]
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "recording_id"], ["recordings.tenant_id", "recordings.id"]
        ),
    )


class WidgetDialer(Owned, Base):
    __tablename__ = "widget_dialers"
    operator_id: Mapped[UUID]
    amo_user_id: Mapped[int] = mapped_column(BigInteger)
    client_request_id: Mapped[UUID]
    browser_session_id: Mapped[UUID | None]
    state: Mapped[str] = mapped_column(String(16), default="draft", server_default="draft")
    reason: Mapped[str] = mapped_column(String(80), default="", server_default="")
    delay_seconds: Mapped[int] = mapped_column(default=0, server_default="0")
    last_call_ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=func.now())
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "operator_id", "client_request_id", name="uq_widget_dialer_request"),
        ForeignKeyConstraint(["tenant_id", "operator_id"], ["operators.tenant_id", "operators.id"], ondelete="CASCADE"),
        CheckConstraint("state IN ('draft','running','paused','completed','stopped')", name="ck_widget_dialer_state"),
        CheckConstraint("delay_seconds BETWEEN 0 AND 3600", name="ck_widget_dialer_delay"),
        Index("uq_widget_dialer_open", "tenant_id", "operator_id", unique=True,
              postgresql_where=text("state IN ('draft','running','paused')")),
    )


class WidgetDialerItem(Owned, Base):
    __tablename__ = "widget_dialer_items"
    dialer_id: Mapped[UUID]
    position: Mapped[int]
    lead_id: Mapped[int] = mapped_column(BigInteger)
    contact_id: Mapped[int] = mapped_column(BigInteger)
    pipeline_id: Mapped[int] = mapped_column(BigInteger)
    status_id: Mapped[int] = mapped_column(BigInteger)
    lead_name: Mapped[str] = mapped_column(String(120), default="")
    contact_name: Mapped[str] = mapped_column(String(120), default="")
    phone: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), default="waiting", server_default="waiting")
    reason: Mapped[str] = mapped_column(String(80), default="", server_default="")
    call_id: Mapped[UUID | None] = mapped_column(ForeignKey("widget_calls.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, server_default=func.now())
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "dialer_id"], ["widget_dialers.tenant_id", "widget_dialers.id"], ondelete="CASCADE"),
        UniqueConstraint("dialer_id", "position", name="uq_widget_dialer_position"),
        UniqueConstraint("dialer_id", "contact_id", name="uq_widget_dialer_contact"),
        UniqueConstraint("dialer_id", "phone", name="uq_widget_dialer_phone"),
        CheckConstraint("position > 0", name="ck_widget_dialer_position"),
        CheckConstraint("state IN ('waiting','active','completed','failed','skipped','removed')", name="ck_widget_dialer_item_state"),
        Index("ix_widget_dialer_queue", "tenant_id", "dialer_id", "position"),
        Index("uq_widget_dialer_active", "dialer_id", unique=True, postgresql_where=text("state = 'active'")),
    )
