import argparse
import logging
import random
import re
import signal
import threading
import time
from datetime import timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import String, cast, delete, or_, select
from sqlalchemy.exc import DBAPIError

from ats.adapters import (
    AMI,
    AmoCRM,
    DeliveryUnknown,
    Megafon,
    Rejected,
    Retryable,
    delivery_failure_detail,
)
from ats.amo_context import contact_context, reference_data
from ats.callback_affinity import remember_outbound
from ats.config import settings
from ats.db import session_factory
from ats.domain import ACTIVE, DIAL_STATUSES, EVIDENCE_REQUIRED, Problem, next_state
from ats.models import (
    AmoSyncJob,
    Attempt,
    BlacklistEntry,
    CallbackAffinity,
    CallerNumber,
    CallLeg,
    Campaign,
    CampaignItem,
    Contact,
    InboundCall,
    Inbox,
    Operator,
    Outbox,
    QueueEntry,
    RuntimeLog,
    Template,
    Tenant,
    User,
    WidgetCall,
    WorkspaceSettings,
    now,
)
from ats.repositories import TenantRepository
from ats.services import drain_inbox, finish_attempt, ingest, schedule_one, validate_route
from ats.workspace_service import admit_crm_contact, block_crm_contacts

log = logging.getLogger("ats.worker")


def backoff(attempts, retry_after=0):
    return max(retry_after, min(3600, 2 ** min(attempts, 11)) + random.uniform(0, 1))


def claim(db, kind):
    row = db.scalar(
        select(Outbox)
        .where(
            Outbox.kind == kind,
            ((Outbox.status == "pending") & (Outbox.available_at <= now()))
            | ((Outbox.status == "leased") & (Outbox.lease_until < now())),
        )
        .order_by(Outbox.available_at)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if not row:
        return None
    # For CRM an expired lease may mean an acknowledged POST wasn't saved locally.
    if kind == "crm" and row.status == "leased":
        row.status, row.last_error = "unknown", "worker_lost_after_claim"
        return None
    row.status, row.lease_token = "leased", uuid4()
    row.lease_until = now() + timedelta(seconds=60)
    row.attempts += 1
    db.flush()
    return row.id, row.lease_token, row.tenant_id, row.payload, row.attempts


def complete_job(db, job_id, token, status="done", error="", delay=0):
    row = db.scalar(
        select(Outbox).where(Outbox.id == job_id, Outbox.lease_token == token).with_for_update()
    )
    if row is None or row.status != "leased":
        return
    row.status, row.last_error = status, error
    row.available_at = now() + timedelta(seconds=delay)
    row.lease_until, row.lease_token = None, None
    if error:
        db.add(
            RuntimeLog(
                tenant_id=row.tenant_id,
                level="WARNING" if status == "pending" else "ERROR",
                component=row.kind,
                code=error,
                entity_id=row.id,
            )
        )


class Worker:
    def __init__(self, factory=None, drivers=None, crm=None):
        self.factory = factory or session_factory()
        self.drivers = drivers or {}
        self.crm = crm
        self.injected_crm = crm is not None
        self.crm_drivers = {}
        self._retention_next = 0
        self._ami_config = None
        self._ami_refresh_at = 0
        self._inbound_next = 0
        self._inbound_thread = None
        self._inbound_sample = None

    def retention(self):
        if time.monotonic() < self._retention_next:
            return
        self._retention_next = time.monotonic() + 60
        from ats.retention import run_due

        run_due(self.factory)

    def maintain_ami(self):
        """Subscribe on cold start with the same tenant profile used by outbound calls."""
        from ats.connections import settings_for_tenant

        tenant_id = settings().telephony_tenant_id
        if not tenant_id:
            return None
        if not self._ami_config or time.monotonic() >= self._ami_refresh_at:
            with self.factory() as db:
                self._ami_config = settings_for_tenant(db, tenant_id)
            self._ami_refresh_at = time.monotonic() + 15
        config = self._ami_config
        if not (config.live_calls_enabled or config.inbound_enabled) or not config.ami_secret.get_secret_value():
            stale = self.drivers.pop(("multicom_ami", str(tenant_id)), None)
            if stale:
                stale.close()
            return None
        driver = self.driver("multicom_ami", tenant_id, config)
        connected = driver.sock is not None
        driver.connect()
        if not connected:
            log.info("ami_listener_connected inbound=%s", config.inbound_enabled)
        return driver

    def _sample_inbound(self, tenant_id, driver):
        from ats.inbound_reconciliation import sweep

        sample, self._inbound_sample = self._inbound_sample, None
        connection = driver.sock
        if connection is None:
            return
        previous = sample[2] if sample and sample[0] == tenant_id and sample[1] is connection else {}
        try:
            pending, count = sweep(self.factory, tenant_id, driver, previous, connection=connection)
            if pending and driver.sock is connection:
                self._inbound_sample = tenant_id, connection, pending
            if count:
                log.info("inbound_ringing_reconciled count=%d", count)
        except Exception as exc:
            # Drop evidence on any failure. No credentials, phone numbers or SQL.
            log.warning("inbound_reconciliation_deferred type=%s", type(exc).__name__)

    def check_inbound(self, driver):
        if not driver or not self._ami_config.inbound_enabled or time.monotonic() < self._inbound_next:
            return
        if self._inbound_thread and self._inbound_thread.is_alive():
            return
        self._inbound_next = time.monotonic() + 15
        # The AMI reader handles replies. Never block it or the dial queue on
        # CoreShowChannels, and never create another AMI login for this check.
        self._inbound_thread = threading.Thread(
            target=self._sample_inbound, args=(self._ami_config.telephony_tenant_id, driver),
            name="inbound-check", daemon=True,
        )
        self._inbound_thread.start()

    def ami_event(self, frame):
        # A failed event transaction must not kill AMI's response reader. Retry
        # only transactions PostgreSQL explicitly rolled back, never Originate.
        for retry in range(3):
            try:
                self._persist_ami_event(frame)
                return
            except DBAPIError as exc:
                code = getattr(exc.orig, "sqlstate", None)
                if code in {"40P01", "40001"} and retry < 2:
                    log.warning("ami_event_persist_retry sqlstate=%s", code)
                    continue
                log.error("ami_event_persist_failed type=%s", type(exc).__name__)
                return
            except Exception as exc:
                log.error("ami_event_persist_failed type=%s", type(exc).__name__)
                return

    def _persist_ami_event(self, frame):
        config = self._ami_config or settings()
        from ats.amd import handle_frame as handle_amd
        from ats.callbacks import handle_frame
        from ats.inbound import handle_inbound_frame

        if handle_amd(self.factory, config.telephony_tenant_id, frame):
            return
        if handle_frame(self.factory, config.telephony_tenant_id, frame):
            return
        if handle_inbound_frame(self.factory, config, frame):
            return
        if frame.get("Event") == "OriginateResponse" and frame.get("ActionID"):
            try:
                with self.factory.begin() as db:
                    db.scalar(select(Tenant).where(Tenant.id == config.telephony_tenant_id).with_for_update())
                    attempt = db.scalar(
                        select(Attempt)
                        .where(
                            Attempt.id == UUID(frame["ActionID"]),
                            Attempt.tenant_id == settings().telephony_tenant_id,
                        )
                        .with_for_update()
                    )
                    if attempt and frame.get("Channel") and len(frame["Channel"]) <= 160:
                        attempt.channel = frame["Channel"]
                        attempt.updated_at = now()
            except (ValueError, TypeError):
                pass
        if frame.get("Event") == "Hangup":
            channels = {str(frame.get("Channel") or ""), str(frame.get("Linkedid") or "")}
            channels.discard("")
            if channels:
                try:
                    with self.factory.begin() as db:
                        # Allocators take Tenant -> Attempt. Taking Attempt
                        # first deadlocks with Inbox's Tenant foreign key.
                        db.scalar(select(Tenant).where(Tenant.id == config.telephony_tenant_id).with_for_update())
                        attempt = db.scalar(
                            select(Attempt)
                            .where(
                                Attempt.tenant_id == settings().telephony_tenant_id,
                                Attempt.channel.in_(channels),
                                Attempt.status.in_(ACTIVE),
                            )
                            .with_for_update()
                        )
                        if attempt:
                            payload = {}
                            cause = frame.get("Cause", "")
                            if cause.isascii() and cause.isdigit() and 0 <= int(cause) <= 127:
                                payload["hangup_cause"] = int(cause)
                            ingest(
                                db,
                                attempt.tenant_id,
                                "multicom_ami",
                                f"{attempt.id}:hangup:{frame.get('Uniqueid', '')}",
                                str(attempt.id),
                                "channel_hangup",
                                payload,
                                available_at=now() + timedelta(seconds=3),
                            )
                    return
                except (ValueError, TypeError):
                    pass
        external = event = None
        if frame.get("Event") == "UserEvent" and frame.get("UserEvent") == "ATSCall":
            external, event = frame.get("AttemptID"), frame.get("State")
        elif frame.get("Event") == "OriginateResponse" and frame.get("Response") == "Failure":
            external, event = frame.get("ActionID"), "failed"
        if event not in {"answered", "completed", "failed"} or not external:
            return
        try:
            UUID(external)
        except ValueError:
            return
        payload = {}
        if frame.get("DialStatus") in DIAL_STATUSES:
            payload["dial_status"] = frame["DialStatus"]
        if frame.get("Event") == "OriginateResponse":
            reason = frame.get("Reason", "")
            if reason.isascii() and reason.isdigit() and 0 <= int(reason) <= 255:
                payload["originate_reason"] = int(reason)
        if frame.get("ReasonCode") in {"media_failed", "playback_failed", "operator_unavailable"}:
            payload["reason"] = frame["ReasonCode"]
        if frame.get("Event") == "OriginateResponse" and frame.get("Reason") == "5":
            payload["reason"] = "busy"
        if frame.get("ResultB64"):
            import base64
            import json

            try:
                if len(frame["ResultB64"]) > 6000:
                    raise ValueError("media result limit")
                result = json.loads(base64.b64decode(frame["ResultB64"], validate=True))
                if not isinstance(result, dict) or not isinstance(result.get("qualified"), bool):
                    raise ValueError("media result shape")
                transcript = result.get("transcript", [])
                if not isinstance(transcript, list):
                    raise ValueError("transcript shape")
                payload["agent_result"] = {
                    "qualified": result["qualified"],
                    "transcript": transcript[:10],
                }
            except (ValueError, TypeError, KeyError):
                payload["reason"] = "invalid_media_result"
        if frame.get("DialStatus") in {"BUSY", "NOANSWER"}:
            payload["reason"] = "busy" if frame["DialStatus"] == "BUSY" else "no_answer"
        with self.factory.begin() as db:
            db.scalar(select(Tenant).where(Tenant.id == config.telephony_tenant_id).with_for_update())
            if frame.get("Channel") and len(frame["Channel"]) <= 160:
                call = db.scalar(
                    select(Attempt)
                    .where(
                        Attempt.id == UUID(external),
                        Attempt.tenant_id == config.telephony_tenant_id,
                    )
                    .with_for_update()
                )
                if call:
                    if call.call_flow in {"mobile_callback", "browser_callback"}:
                        return
                    call.channel = frame["Channel"]
            ingest(
                db,
                config.telephony_tenant_id,
                "multicom_ami",
                f"{external}:{event}",
                external,
                event,
                payload,
            )

    def driver(self, route, tenant_id=None, config=None):
        key = (route, str(tenant_id or "deployment"))
        # Preserve dependency injection used by provider contract tests and
        # operators' dry-run adapters while production instances remain tenant keyed.
        if key not in self.drivers and route in self.drivers:
            return self.drivers[route]
        if route == "multicom_ami" and config and self._ami_config and tenant_id == self._ami_config.telephony_tenant_id:
            # A dispatch can pick up rotated credentials before the next refresh.
            self._ami_config = config
        if key not in self.drivers:
            config = config or settings()
            if route == "multicom_ami":
                self.drivers[key] = AMI(config, self.ami_event)
            elif route == "megafon_vats":
                self.drivers[key] = Megafon(config)
        elif route == "multicom_ami" and config and hasattr(self.drivers[key], "update_config"):
            self.drivers[key].update_config(config)
        return self.drivers[key]

    def schedule(self):
        with self.factory() as db:
            tenants = list(db.scalars(select(Tenant.id)).all())
        for tenant_id in tenants:
            try:
                with self.factory.begin() as db:
                    schedule_one(db, tenant_id)
                    options = db.scalar(
                        TenantRepository(db, tenant_id).query(WorkspaceSettings)
                    )
                    values = options.values if options else {}
                    if values.get("amo_sync_enabled"):
                        latest = db.scalar(
                            select(AmoSyncJob)
                            .where(AmoSyncJob.tenant_id == tenant_id)
                            .order_by(AmoSyncJob.created_at.desc())
                            .limit(1)
                        )
                        interval = int(values.get("amo_sync_interval_minutes", 15))
                        if latest is None or latest.created_at < now() - timedelta(minutes=interval):
                            job = AmoSyncJob(tenant_id=tenant_id, mode="scheduled", status="queued", counts={})
                            db.add(job)
                            db.flush()
                            db.add(Outbox(tenant_id=tenant_id, kind="crm_sync", dedupe_key=f"amo-sync:{job.id}", payload={"job_id": str(job.id)}))
            except Problem as e:
                log.warning("allocation_blocked tenant=%s code=%s", tenant_id, e.code)

    def inbox(self):
        for _ in range(100):
            with self.factory.begin() as db:
                if not drain_inbox(db):
                    break
        self.diagnostic_job()
        from ats.media import attach_recordings

        attach_recordings(self.factory)

    def telephony(self):
        self.call_control()
        with self.factory.begin() as db:
            job = claim(db, "telephony")
        if not job:
            return False
        job_id, token, tenant_id, payload, attempts = job
        attempt_id = UUID(payload["attempt_id"])
        # The initiator may differ from the participant. Read CRM before acquiring
        # the allocation mutex and before sending anything to the provider.
        try:
            from ats.connections import settings_for_tenant
            from ats.widget_context import verify_responsible

            with self.factory() as db:
                call = db.scalar(select(WidgetCall).join(CampaignItem, (
                    CampaignItem.campaign_id == WidgetCall.campaign_id
                )).join(Attempt, Attempt.item_id == CampaignItem.id).where(
                    WidgetCall.tenant_id == tenant_id, Attempt.id == attempt_id, Attempt.status == "prepared",
                ))
                if call:
                    verify_responsible(db, call, settings_for_tenant(db, tenant_id), AmoCRM)
        except Retryable as exc:
            with self.factory.begin() as db:
                complete_job(db, job_id, token, "pending", exc.code, backoff(attempts, exc.retry_after))
            return True
        except (Problem, Rejected, ValueError, TypeError, KeyError) as exc:
            with self.factory.begin() as db:
                db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
                attempt = TenantRepository(db, tenant_id).get(Attempt, attempt_id, lock=True)
                if attempt.status == "prepared":
                    finish_attempt(db, attempt, "failed", getattr(exc, "code", "crm_context_invalid"))
                complete_job(db, job_id, token)
            return True
        with self.factory.begin() as db:
            # Serialize with pause/allocation. No network request holds this lock.
            tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
            repo = TenantRepository(db, tenant_id)
            attempt = repo.get(Attempt, attempt_id, lock=True)
            if attempt.status != "prepared":
                if attempt.status == "dispatching":
                    attempt.status, attempt.reason = "unknown", "dispatch_worker_lost"
                complete_job(db, job_id, token)
                return True
            item = repo.get(CampaignItem, attempt.item_id)
            contact = repo.get(Contact, item.contact_id, lock=True)
            campaign = repo.get(Campaign, item.campaign_id)
            widget_call = db.scalar(repo.query(WidgetCall).where(WidgetCall.campaign_id == campaign.id))
            if widget_call and (widget_call.cancel_requested or widget_call.expires_at <= now()):
                finish_attempt(db, attempt, "failed", "cancelled_by_user" if widget_call.cancel_requested else "widget_queue_timeout")
                complete_job(db, job_id, token)
                return True
            local = now().astimezone(ZoneInfo(tenant.timezone))
            hour = local.hour
            if campaign.status != "running" or (not widget_call and not (
                campaign.window_start <= hour < campaign.window_end
                and local.weekday() in campaign.weekdays
            )):
                complete_job(db, job_id, token, "pending", delay=5)
                return True
            if (
                not contact.consent
                or contact.blocked
                or contact.archived
                or db.scalar(
                    repo.query(BlacklistEntry).where(BlacklistEntry.phone == contact.phone)
                )
            ):
                finish_attempt(db, attempt, "failed")
                attempt.reason = "consent_withdrawn"
                complete_job(db, job_id, token)
                return True
            route, phone = attempt.route, contact.phone
            if attempt.phone and phone != attempt.phone:
                finish_attempt(db, attempt, "failed", "contact_phone_changed")
                complete_job(db, job_id, token)
                return True
            caller_number = attempt.caller_number
            provider_options = db.scalar(repo.query(WorkspaceSettings))
            megafon_user = (provider_options.values if provider_options else {}).get("megafon_user")
            template = repo.get(Template, campaign.template_id) if campaign.template_id else None
            media_inputs = (
                (attempt, campaign, template, contact) if route == "multicom_ami" else None
            )
            queue = db.scalar(repo.query(QueueEntry).where(QueueEntry.attempt_id == attempt.id))
            operator_ext, megafon_operator_user = "", ""
            callback_operator_phone, callback_endpoint = "", ""
            mobile_callback = attempt.call_flow == "mobile_callback"
            browser_callback = attempt.call_flow == "browser_callback"
            if queue and queue.operator_id:
                operator = repo.get(Operator, queue.operator_id)
                operator_ext = operator.extension
                if route == "megafon_vats":
                    operator_user = repo.get(User, operator.user_id)
                    megafon_operator_user = operator.megafon_user.strip() or operator_user.login
            try:
                from ats.connections import settings_for_tenant

                runtime_config = settings_for_tenant(db, tenant_id)
                if route == "megafon_vats" and campaign.mode == "operator" and not megafon_operator_user:
                    raise Problem(409, "megafon_operator_not_assigned")
                validate_route(
                    tenant_id,
                    route,
                    db,
                    require_megafon_user=not bool(megafon_operator_user),
                    mode=campaign.mode,
                    template_id=campaign.template_id,
                    operator_id=queue.operator_id if queue else None,
                    connection_method=(campaign.schedule or {}).get("connection_method"),
                )
                if mobile_callback or browser_callback:
                    from ats.callbacks import validate_mobile

                    leg = db.scalar(repo.query(CallLeg).where(
                        CallLeg.attempt_id == attempt.id, CallLeg.role == "operator"
                    ))
                    if not queue or not queue.operator_id or not leg:
                        raise Problem(409, "callback_operator_missing")
                    user = repo.get(User, operator.user_id)
                    if (
                        not user.active or user.role != "operator" or operator.status != "busy"
                        or (mobile_callback and (not widget_call and operator.connection_method != "mobile"))
                        or (mobile_callback and operator.mobile_phone != leg.phone)
                    ):
                        raise Problem(409, "callback_operator_changed")
                    if mobile_callback:
                        validate_mobile(runtime_config, operator, phone)
                    else:
                        from ats.webrtc import check_device

                        device = check_device(db, runtime_config, operator, widget_call.browser_session_id if widget_call else None)
                        if device.endpoint != attempt.route_snapshot.get("operator_endpoint"):
                            raise Problem(409, "callback_operator_changed")
                    callback_operator_phone = leg.phone
                    callback_endpoint = attempt.route_snapshot.get("endpoint", "")
                    media_inputs = None
                if route == "multicom_ami":
                    number = db.scalar(
                        repo.query(CallerNumber).where(CallerNumber.phone == caller_number)
                    )
                    if (
                        number and (not number.enabled or not number.verified or number.quarantined)
                    ) or (not number and caller_number != runtime_config.ami_caller_id):
                        raise Problem(409, "caller_number_unavailable")
                if not runtime_config.destination_allowed(phone):
                    raise Problem(409, "destination_not_allowed")
            except Problem as e:
                finish_attempt(db, attempt, "failed")
                attempt.reason = e.code
                complete_job(db, job_id, token, "dead", e.code)
                return True
            dispatched_at = now()
            attempt.status, attempt.updated_at = "dispatching", dispatched_at
            from ats.workspace_service import event

            event(db, attempt, "dispatching")
            if route == "multicom_ami":
                attempt.external_id = str(attempt_id)
                from ats.amd import prepare as prepare_amd

                prepare_amd(db, attempt, runtime_config)
        # Crash from here until persisted response is ambiguous. No automatic redial.
        try:
            from ats.connections import settings_for_tenant

            with self.factory() as config_db:
                runtime_config = settings_for_tenant(config_db, tenant_id)
                if route == "multicom_ami":
                    from ats.amd import frozen_config
                    from ats.models import AnswerDetection

                    runtime_config = frozen_config(runtime_config, config_db.get(AnswerDetection, attempt_id))
            media = False
            if media_inputs:
                from ats.media import prepare_media

                media = prepare_media(*media_inputs, config=runtime_config)
            driver = self.driver(route, tenant_id, runtime_config)
            if mobile_callback:
                external_id = driver.originate_callback(
                    attempt_id, callback_operator_phone, phone, caller_number, callback_endpoint,
                )
            elif browser_callback:
                external_id = driver.originate_browser(
                    attempt_id, queue.operator_id, phone, caller_number, callback_endpoint,
                    attempt.route_snapshot["operator_endpoint"], attempt.route_snapshot["operator_call_token"],
                )
            else:
                external_id = (
                    driver.originate(
                        attempt_id,
                        phone,
                        caller_id=caller_number,
                        media=media,
                        operator_ext=operator_ext,
                    )
                    if route == "multicom_ami"
                    else driver.originate(
                        attempt_id, phone, user=megafon_operator_user or megafon_user
                    )
                )
        except Problem as e:
            with self.factory.begin() as db:
                db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
                row = TenantRepository(db, tenant_id).get(Attempt, attempt_id, lock=True)
                finish_attempt(db, row, "failed", e.code)
                complete_job(db, job_id, token, "dead", e.code)
            return True
        except (DeliveryUnknown, Retryable, Rejected) as e:
            with self.factory.begin() as db:
                db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
                row = TenantRepository(db, tenant_id).get(Attempt, attempt_id, lock=True)
                if isinstance(e, (Retryable, Rejected)):
                    finish_attempt(db, row, "failed", getattr(e, "code", "provider_rejected"))
                elif row.status not in {"completed", "failed"}:
                    row.status = "unknown"
                if row.status not in {"completed", "failed"}:
                    row.reason = getattr(e, "code", "provider_delivery_unknown")
                complete_job(
                    db, job_id, token, "unknown" if row.status == "unknown" else "done", row.reason
                )
                if (
                    isinstance(e, DeliveryUnknown) and row.status == "unknown"
                    and row.route == "multicom_ami"
                    and row.call_flow in {"mobile_callback", "browser_callback"}
                ):
                    from ats.callbacks import queue_reconciliation

                    event(db, row, "unknown", delivery_failure_detail(e))
                    queue_reconciliation(db, row)
            return True
        with self.factory.begin() as db:
            db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
            row = TenantRepository(db, tenant_id).get(Attempt, attempt_id, lock=True)
            row.external_id = external_id
            row.status, row.updated_at = next_state(row.status, "accepted"), now()
            if not mobile_callback and not browser_callback:
                remember_outbound(db, row, dispatched_at)
            complete_job(db, job_id, token)
        return True

    def call_control(self):
        with self.factory.begin() as db:
            job = claim(db, "control")
        if not job:
            return False
        job_id, token, tenant_id, payload, attempts = job
        callback_control = False
        try:
            with self.factory() as db:
                call = TenantRepository(db, tenant_id).get(Attempt, UUID(payload["attempt_id"]))
                channel, status = call.channel, call.status
                callback_control = payload.get("command") in {"hangup", "callback_reconcile"} and call.call_flow in {"mobile_callback", "browser_callback"}
                if not callback_control and payload.get("command") == "hangup" and payload.get("channel"):
                    candidate = payload["channel"]
                    if candidate != call.channel and not db.scalar(select(CallLeg.id).where(
                        CallLeg.tenant_id == tenant_id, CallLeg.attempt_id == call.id, CallLeg.channel == candidate,
                    )):
                        raise Rejected("call_channel_unavailable")
                    channel = candidate
            if status not in {"completed", "failed"}:
                from ats.connections import settings_for_tenant

                with self.factory() as config_db:
                    runtime_config = settings_for_tenant(config_db, tenant_id)
                if (tenant_id != runtime_config.telephony_tenant_id or
                    (not callback_control and not channel.startswith(("Local/", "PJSIP/", "SIP/")))):
                    raise Rejected("call_channel_unavailable")
                driver = self.driver("multicom_ami", tenant_id, runtime_config)
                driver.connect()
                if callback_control:
                    from ats.call_reconciliation import reconcile_callback

                    result = reconcile_callback(self.factory, tenant_id, call.id, driver,
                                                hangup=payload.get("command") == "hangup")
                    with self.factory.begin() as db:
                        complete_job(db, job_id, token, "done" if result["state"] == "terminal" else "pending",
                                     delay=10 if result["state"] == "live" else 2)
                    return True
                elif payload.get("command") == "callback_authorize":
                    from ats.callbacks import authorize_customer

                    with self.factory.begin() as db:
                        db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
                        current = TenantRepository(db, tenant_id).get(Attempt, call.id, lock=True)
                        allowed = authorize_customer(db, current, runtime_config)
                    driver.action("Setvar", [
                        ("Channel", channel), ("Variable", "ATS_CALLBACK_DECISION"),
                        ("Value", "allow" if allowed else "deny"),
                    ])
                else:
                    driver.action("Hangup", [("Channel", channel)])
        except Problem as exc:
            with self.factory.begin() as db:
                complete_job(db, job_id, token, "dead", exc.code)
        except (Rejected, Retryable, DeliveryUnknown) as exc:
            with self.factory.begin() as db:
                complete_job(
                    db,
                    job_id,
                    token,
                    "pending" if callback_control else "unknown" if isinstance(exc, DeliveryUnknown) else "dead",
                    getattr(exc, "code", "hangup_outcome_unknown"),
                    delay=min(30, 2 ** min(attempts, 5)) if callback_control else 0,
                )
        else:
            with self.factory.begin() as db:
                complete_job(db, job_id, token)
        return True

    def crm_job(self):
        with self.factory.begin() as db:
            job = claim(db, "crm")
        if not job:
            return False
        job_id, token, tenant_id, payload, attempts = job
        try:
            from ats.connections import settings_for_tenant

            with self.factory() as config_db:
                runtime_config = settings_for_tenant(config_db, tenant_id)
            if not runtime_config.crm_enabled and not self.injected_crm:
                raise Rejected("crm_disabled")
            if not self.injected_crm and tenant_id != runtime_config.amo_tenant_id:
                raise Rejected("crm_tenant_not_bound")
            with self.factory() as db:
                repo = TenantRepository(db, tenant_id)
                widget_context = {}
                is_widget_call = False
                if "inbound_id" in payload:
                    attempt = repo.get(InboundCall, UUID(payload["inbound_id"]))
                    widget_context = attempt.crm_context or {}
                    contact = repo.get(Contact, attempt.contact_id) if attempt.contact_id else None
                    deleted = attempt.contact_snapshot or {}
                    if contact is None and not deleted:
                        raise Rejected("inbound_contact_missing")
                    direction, duration = "inbound", attempt.duration_seconds
                else:
                    attempt = repo.get(Attempt, UUID(payload["attempt_id"]))
                    item = repo.get(CampaignItem, attempt.item_id)
                    contact = repo.get(Contact, item.contact_id) if item.contact_id else None
                    deleted = attempt.agent_result or {}
                    widget_call = db.scalar(repo.query(WidgetCall).where(WidgetCall.campaign_id == item.campaign_id))
                    is_widget_call = widget_call is not None
                    widget_context = (widget_call.crm_context or {}) if widget_call else {}
                    direction = "outbound"
                    duration = (
                        max(0, int(((attempt.bridge_ended_at or attempt.ended_at) - attempt.answered_at).total_seconds()))
                        if attempt.ended_at and attempt.answered_at and not (attempt.agent_result or {}).get("duration_unconfirmed")
                        else 0
                    )
                crm_id = widget_context.get("contact_id") or (contact.crm_contact_id if contact else deleted.get("crm_contact_id"))
                status, attempt_id = attempt.status, attempt.id
                contact_id = contact.id if contact else None
                phone = attempt.phone or (contact.phone if contact else "")
                name = contact.name if contact else (getattr(attempt, "contact_name", "") or deleted.get("name", ""))
                created_at = attempt.created_at
                provider = db.scalar(repo.query(WorkspaceSettings))
                options = provider.values if provider else {}
            crm = self.crm
            if crm is None:
                crm = self.crm_drivers.get(str(tenant_id))
                if crm is None:
                    crm = self.crm_drivers[str(tenant_id)] = AmoCRM(runtime_config)
            if not crm_id and contact_id and options.get("amo_auto_create_contacts") and not self.injected_crm:
                crm_id = self.resolve_crm_contact(
                    tenant_id,
                    contact_id,
                    name,
                    phone,
                    options.get("amo_responsible_user_id"),
                    crm,
                )
            if not crm_id:
                raise Rejected("crm_contact_mapping_missing")
            responsible = payload.get("amo_responsible_user_id") or options.get("amo_responsible_user_id")
            crm.send(attempt_id, crm_id, status)
            if not self.injected_crm:
                crm.register_call(
                    attempt_id,
                    phone,
                    status,
                    created_at,
                    duration,
                    responsible,
                    direction,
                    payload.get("recording_url"),
                    source=getattr(attempt, "route", "ATS"),
                )
                if options.get("amo_auto_create_tasks") and not is_widget_call:
                    crm.create_task(
                        attempt_id,
                        widget_context.get("entity_id") or crm_id,
                        options.get("task_due_hours", 24),
                        responsible,
                        entity_type=widget_context.get("entity_type") or "contacts",
                    )
        except Retryable as e:
            with self.factory.begin() as db:
                complete_job(
                    db,
                    job_id,
                    token,
                    "pending" if attempts < 8 else "dead",
                    e.code,
                    backoff(attempts, e.retry_after),
                )
        except Rejected as e:
            with self.factory.begin() as db:
                complete_job(db, job_id, token, "dead", e.code)
        except DeliveryUnknown:
            with self.factory.begin() as db:
                complete_job(db, job_id, token, "unknown", "crm_write_outcome_unknown")
        except Problem as exc:
            with self.factory.begin() as db:
                complete_job(db, job_id, token, "dead", exc.code)
        else:
            with self.factory.begin() as db:
                complete_job(db, job_id, token)
        return True

    def crm_sync_job(self):
        """Apply queued amoCRM webhook/scheduled contact changes idempotently."""
        with self.factory.begin() as db:
            job = claim(db, "crm_sync")
        if not job:
            return False
        job_id, token, tenant_id, payload, attempts = job
        try:
            from ats.connections import settings_for_tenant
            from ats.schemas import phone_from_import

            with self.factory() as config_db:
                runtime_config = settings_for_tenant(config_db, tenant_id)
                provider_row = config_db.scalar(
                    select(WorkspaceSettings).where(WorkspaceSettings.tenant_id == tenant_id)
                )
                provider_values = provider_row.values if provider_row else {}
                amo_values = provider_values.get("amocrm", provider_values)
                pipeline_id = amo_values.get("pipeline_id")
                status_id = amo_values.get("status_id")
            if not runtime_config.crm_enabled or runtime_config.amo_tenant_id != tenant_id:
                raise Rejected("crm_tenant_not_bound")
            crm = self.crm_drivers.get(str(tenant_id))
            if crm is None:
                crm = self.crm_drivers[str(tenant_id)] = AmoCRM(runtime_config)
            raw_contacts = []
            for page in range(1, 21):
                batch = crm.lead_contacts(
                    page=page,
                    limit=250,
                    pipeline_id=int(pipeline_id) if pipeline_id else None,
                    status_id=int(status_id) if status_id else None,
                )
                raw_contacts.extend(batch)
                if getattr(crm, "last_lead_page_count", len(batch)) < 250:
                    break
            pipelines, statuses, users = reference_data(crm, raw_contacts)
            with self.factory.begin() as db:
                db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
                repo = TenantRepository(db, tenant_id)
                row_job = repo.get(AmoSyncJob, UUID(payload["job_id"]), lock=True)
                row_job.status = "running"
                counts = {"created": 0, "updated": 0, "archived": 0, "blocked": 0, "skipped": 0}
                blacklisted_phones = set(db.scalars(select(BlacklistEntry.phone).where(BlacklistEntry.tenant_id == tenant_id)))
                event_payload = payload.get("payload") or {}
                deleted = event_payload.get("contacts", {}).get("delete", []) if isinstance(event_payload, dict) else []
                deleted = list(deleted) if isinstance(deleted, list) else []
                if isinstance(event_payload, dict):
                    deleted.extend(value for key, value in event_payload.items()
                                   if re.fullmatch(r"contacts\[delete\]\[\d+\]\[id\]", key))
                deleted_ids = {int(raw["crm_contact_id"]) for raw in raw_contacts if raw.get("archived")}
                for entry in deleted:
                    try:
                        deleted_ids.add(int(entry.get("id") if isinstance(entry, dict) else entry))
                    except (TypeError, ValueError):
                        continue
                for crm_id in deleted_ids:
                    counts["blocked"] += len(block_crm_contacts(db, tenant_id, crm_id))
                seen = set()
                for raw in raw_contacts:
                    crm_id = int(raw["crm_contact_id"])
                    if crm_id in deleted_ids:
                        counts["skipped"] += 1
                        continue
                    try:
                        phone = phone_from_import(raw.get("phone", ""))
                    except ValueError:
                        counts["skipped"] += 1
                        continue
                    if phone in seen:
                        counts["skipped"] += 1
                        continue
                    seen.add(phone)
                    existing = db.scalar(repo.query(Contact).where(Contact.phone == phone).with_for_update())
                    if existing is None:
                        mapped = db.scalars(repo.query(Contact).where(Contact.crm_contact_id == crm_id).limit(2).with_for_update()).all()
                        if len(mapped) > 1:
                            counts["skipped"] += 1
                            continue
                        existing = mapped[0] if mapped else None
                    if existing and existing.crm_contact_id not in (None, crm_id):
                        counts["skipped"] += 1
                        continue
                    if existing is None:
                        existing = repo.add(Contact, name=raw["name"], phone=phone, email=raw["email"], group=raw["group"], source="amoCRM", consent=True, consent_source="amoCRM", crm_contact_id=crm_id, crm_context=contact_context(raw, pipelines, statuses, users))
                        counts["created"] += 1
                    else:
                        existing.name, existing.phone, existing.email, existing.group = raw["name"], phone, raw["email"], raw["group"]
                        existing.crm_contact_id, existing.source = crm_id, "amoCRM"
                        existing.crm_context = contact_context(raw, pipelines, statuses, users)
                        counts["updated"] += 1
                    admit_crm_contact(db, existing, blacklisted=phone in blacklisted_phones)
                row_job.counts, row_job.status, row_job.updated_at = counts, "completed", now()
                if payload.get("event_key"):
                    event_row = db.scalar(repo.query(Inbox).where(Inbox.event_key == payload["event_key"]).with_for_update())
                    if event_row:
                        event_row.status = "processed"
                complete_job(db, job_id, token)
        except (Retryable, Rejected) as exc:
            with self.factory.begin() as db:
                complete_job(db, job_id, token, "pending" if attempts < 8 else "dead", exc.code, backoff(attempts, getattr(exc, "retry_after", 0)))
        except Exception:
            with self.factory.begin() as db:
                complete_job(db, job_id, token, "pending" if attempts < 8 else "dead", "crm_sync_failed", backoff(attempts))
        return True

    def resolve_crm_contact(self, tenant_id, contact_id, name, phone, responsible, crm=None):
        """Fence creation per contact; a lost write is reconciled rather than posted again."""
        token = uuid4()
        with self.factory.begin() as db:
            contact = TenantRepository(db, tenant_id).get(Contact, contact_id, lock=True)
            if contact.crm_contact_id:
                return contact.crm_contact_id
            if contact.crm_sync_state == "creating":
                if contact.crm_sync_until and contact.crm_sync_until > now():
                    raise Retryable("crm_contact_creation_busy", 30)
                raise DeliveryUnknown()
            contact.crm_sync_state, contact.crm_sync_token = "creating", token
            contact.crm_sync_until = now() + timedelta(minutes=2)
        try:
            crm_id = (crm or self.crm).ensure_contact(name, phone, responsible)
        except (Retryable, Rejected):
            with self.factory.begin() as db:
                contact = TenantRepository(db, tenant_id).get(Contact, contact_id, lock=True)
                if contact.crm_sync_token == token:
                    contact.crm_sync_state, contact.crm_sync_token, contact.crm_sync_until = (
                        "idle",
                        None,
                        None,
                    )
            raise
        with self.factory.begin() as db:
            contact = TenantRepository(db, tenant_id).get(Contact, contact_id, lock=True)
            if contact.crm_sync_token != token:
                raise DeliveryUnknown()
            contact.crm_contact_id, contact.crm_sync_state = crm_id, "mapped"
            contact.crm_sync_token, contact.crm_sync_until = None, None
        return crm_id

    def watchdog(self):
        with self.factory.begin() as db:
            db.execute(delete(CallbackAffinity).where(CallbackAffinity.expires_at <= now()))
        with self.factory.begin() as db:
            tenants = list(db.scalars(select(Tenant.id).order_by(Tenant.id)).all())
            for tenant_id in tenants:
                db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
                options = db.scalar(
                    select(WorkspaceSettings).where(WorkspaceSettings.tenant_id == tenant_id)
                )
                basic = (options.values if options else {}).get("_legacy_basic", {})
                try:
                    watchdog_minutes = max(1, min(1440, int(basic.get("watchdog_timeout_min", 20))))
                except (TypeError, ValueError):
                    watchdog_minutes = 20
                try:
                    conversation_minutes = max(0, min(1440, int(basic.get("vats_conversation_timeout_min", 30))))
                except (TypeError, ValueError):
                    conversation_minutes = 30
                current = now()
                stale_cutoff = current - timedelta(minutes=watchdog_minutes)
                unknown_cutoff = (
                    current - timedelta(minutes=conversation_minutes)
                    if conversation_minutes
                    else None
                )
                stale_filter = (
                    Attempt.tenant_id == tenant_id,
                    Attempt.reason.not_in(EVIDENCE_REQUIRED),
                    or_(
                        (
                            Attempt.status.in_(
                                ["prepared", "dispatching", "accepted", "answered"]
                            )
                            & (Attempt.updated_at < stale_cutoff)
                        ),
                        (
                            (Attempt.status == "unknown")
                            & (Attempt.updated_at < unknown_cutoff)
                            if unknown_cutoff is not None
                            else False
                        ),
                    ),
                )
                rows = db.scalars(
                    select(Attempt)
                    .where(*stale_filter)
                    .with_for_update(skip_locked=True)
                    .limit(100)
                ).all()
                for row in rows:
                    if row.call_flow in {"mobile_callback", "browser_callback"} and row.status != "prepared":
                        # A timed-out observer cannot prove either external leg has ended.
                        # Keep both channel reservations until evidence/manual reconciliation.
                        row.status, row.reason = "unknown", "callback_evidence_missing"
                        row.updated_at = current
                        from ats.workspace_service import event

                        event(db, row, "unknown", row.reason)
                    elif row.status == "dispatching":
                        # The provider may have accepted the request, so do not
                        # redial. Keep it fenced as unknown until the longer
                        # conversation safety timeout releases the slot.
                        row.status = "unknown"
                        row.reason = "watchdog_dispatch_unknown"
                        row.updated_at = current
                        from ats.workspace_service import event

                        event(db, row, "unknown", row.reason)
                    elif row.status == "unknown":
                        finish_attempt(db, row, "failed", "stale_call_reconciled")
                    else:
                        finish_attempt(db, row, "failed", "provider_terminal_event_missing")
                # Recover also after a crash between recording an ambiguous
                # outcome and scheduling its read-only AMI reconciliation.
                # Existing leased/pending jobs keep their lease and backoff.
                from ats.callbacks import queue_reconciliation

                covered = select(Outbox.id).where(
                    Outbox.tenant_id == Attempt.tenant_id,
                    Outbox.dedupe_key == "callback-reconcile:" + cast(Attempt.id, String),
                    Outbox.status.in_(["pending", "leased"]),
                ).exists()
                uncertain = db.scalars(
                    select(Attempt).where(
                        Attempt.tenant_id == tenant_id, Attempt.route == "multicom_ami",
                        Attempt.call_flow.in_(["mobile_callback", "browser_callback"]),
                        Attempt.status == "unknown", ~covered,
                    ).order_by(Attempt.updated_at, Attempt.id)
                    .with_for_update(skip_locked=True).limit(100)
                ).all()
                for row in uncertain:
                    queue_reconciliation(db, row)

    def diagnostic_job(self):
        """Read-only provider probes run outside API requests and DB transactions."""
        import httpx

        from ats.adapters import https_origin

        with self.factory.begin() as db:
            job = claim(db, "diagnostic")
        if not job:
            return False
        if job[3].get("sync"):
            return self.sync_directory(job)
        job_id, token, tenant_id, payload, attempts = job
        provider, code, status = payload["provider"], "connection_ok", "done"
        try:
            from ats.connections import settings_for_tenant

            with self.factory() as config_db:
                if provider == "amocrm":
                    from ats.amo_account import profile_version

                    amo_version = profile_version(config_db, tenant_id)
                config = settings_for_tenant(config_db, tenant_id)
                if provider == "amocrm" and profile_version(config_db, tenant_id) != amo_version:
                    raise Problem(409, "crm_settings_changed")
            if provider == "multicom":
                raise Rejected("multicom_use_ami_check")
            if provider == "ami":
                if (
                    tenant_id != config.telephony_tenant_id
                    or not config.ami_secret.get_secret_value()
                ):
                    raise Rejected("ami_not_configured_for_tenant")
                ami = AMI(config, lambda _: None)
                try:
                    ami.connect()
                    ami.action("Ping", [])
                finally:
                    ami.close()
            else:
                if provider == "amocrm":
                    if (
                        tenant_id != config.amo_tenant_id
                        or not config.amo_access_token.get_secret_value()
                    ):
                        raise Rejected("crm_not_configured_for_tenant")
                    url = https_origin(config.amo_url) + "/api/v4/account"
                    headers = {
                        "Authorization": "Bearer " + config.amo_access_token.get_secret_value()
                    }
                else:
                    if (
                        tenant_id != config.telephony_tenant_id
                        or not config.megafon_api_key.get_secret_value()
                    ):
                        raise Rejected("megafon_not_configured_for_tenant")
                    url = https_origin(config.megafon_url) + "/crmapi/v1/users"
                    headers = {"X-API-KEY": config.megafon_api_key.get_secret_value()}
                with httpx.Client(timeout=10, follow_redirects=False) as client:
                    response = client.get(url, headers=headers)
                if response.status_code != 200:
                    raise Rejected(f"provider_http_{response.status_code}")
                if provider == "amocrm":
                    from urllib.parse import urlsplit

                    from ats.amo_account import store_account

                    try:
                        account = response.json()
                    except ValueError as exc:
                        raise Rejected("crm_account_response_invalid") from exc
                    subdomain = urlsplit(config.amo_url).hostname.split(".")[0]
                    with self.factory.begin() as db:
                        account_id = store_account(db, tenant_id, account, subdomain, amo_version)
                    payload = {**payload, "account_id": account_id}
        except Problem as exc:
            status, code = "dead", exc.code
        except Retryable as exc:
            # A temporary provider/network failure should remain visible and
            # retry with bounded backoff; a single click must not silently
            # consume a sync request forever.
            status, code = "pending", exc.code
        except (Rejected, DeliveryUnknown, httpx.HTTPError) as exc:
            status, code = "dead", getattr(exc, "code", "provider_unreachable")
        with self.factory.begin() as db:
            if status == "done" and provider == "amocrm" and payload.get("account_id"):
                row = TenantRepository(db, tenant_id).get(Outbox, job_id, lock=True)
                if row.lease_token == token and row.status == "leased":
                    row.payload = payload
            complete_job(
                db,
                job_id,
                token,
                status,
                "" if status == "done" else code,
                backoff(attempts) if status == "pending" else 0,
            )
            db.add(
                RuntimeLog(
                    tenant_id=tenant_id,
                    level="INFO" if status == "done" else "WARNING" if status == "pending" else "ERROR",
                    component=provider,
                    code=code,
                    entity_id=job_id,
                )
            )
        return True

    def sync_directory(self, job):
        from ats.provider_sync import fetch_directory, store_directory

        job_id, token, tenant_id, payload, attempts = job
        provider = payload["provider"]
        try:
            from ats.connections import settings_for_tenant

            with self.factory() as config_db:
                config = settings_for_tenant(config_db, tenant_id)
            binding = config.amo_tenant_id if provider == "amocrm" else config.telephony_tenant_id
            if tenant_id != binding:
                raise Rejected("provider_not_bound_to_tenant")
            values = fetch_directory(config, provider, payload["sync"])
        except Problem as exc:
            with self.factory.begin() as db:
                complete_job(db, job_id, token, "dead", exc.code)
        except Retryable as exc:
            with self.factory.begin() as db:
                complete_job(db, job_id, token, "pending", exc.code, backoff(attempts, exc.retry_after))
        except Rejected as exc:
            with self.factory.begin() as db:
                complete_job(db, job_id, token, "dead", exc.code)
        else:
            with self.factory.begin() as db:
                store_directory(db, tenant_id, provider, payload["sync"], values)
                complete_job(db, job_id, token)
                db.add(
                    RuntimeLog(
                        tenant_id=tenant_id,
                        level="INFO",
                        component=provider,
                        code="directory_sync_completed",
                        entity_id=job_id,
                    )
                )
        return True

    def close(self):
        for driver in self.drivers.values():
            if hasattr(driver, "close"):
                driver.close()
        for driver in self.crm_drivers.values():
            if hasattr(driver, "close"):
                driver.close()
        if self.injected_crm and hasattr(self.crm, "close"):
            self.crm.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=["scheduler", "telephony", "crm", "inbox"])
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    worker, stop = Worker(), threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        while not stop.is_set():
            try:
                if args.role == "scheduler":
                    worker.schedule()
                    worker.watchdog()
                    worker.retention()
                elif args.role == "telephony":
                    driver = worker.maintain_ami()
                    worker.telephony()
                    worker.check_inbound(driver)
                elif args.role == "crm":
                    worker.crm_job()
                    worker.crm_sync_job()
                else:
                    worker.inbox()
            except Exception:
                # Keep the worker alive, but retain the traceback.  A short
                # error-only message made production failures such as a
                # callback parser crash impossible to diagnose from journald.
                log.exception("worker_iteration_failed role=%s", args.role)
            stop.wait(settings().worker_poll_seconds)
    finally:
        worker.close()


if __name__ == "__main__":
    main()
