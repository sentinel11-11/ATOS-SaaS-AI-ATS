import io
import os
import wave
from datetime import timedelta
from pathlib import Path
from uuid import uuid4, uuid5

import pytest
from sqlalchemy import func, select

from ats.callback_affinity import remember_outbound
from ats.config import settings
from ats.media import attach_recordings
from ats.models import (
    AmoSyncItem,
    AmoSyncJob,
    AnswerDetection,
    Attempt,
    Audit,
    CallbackAffinity,
    CallEvent,
    CallLeg,
    Campaign,
    CampaignItem,
    Contact,
    ContactList,
    InboundCall,
    Inbox,
    ListMember,
    Operator,
    Outbox,
    QueueEntry,
    Recording,
    RecordingShare,
    RetentionPolicy,
    RuntimeLog,
    StorageDeletion,
    User,
    WidgetCall,
    now,
)
from ats.retention import cleanup_tenant, delete_files, run_due

URL = "/api/v1/workspace/settings/retention"
PASSWORD = "FixturePasswordOnly.123"


@pytest.fixture
def stored(factory, tenants, monkeypatch, tmp_path):
    for key, value in {
        "ATS_TELEPHONY_TENANT_ID": str(tenants[0]),
        "ATS_CALLBACK_ENABLED": "true",
        "ATS_RECORDINGS_DIR": str(tmp_path / "recordings"),
        "ATS_ASTERISK_RECORDINGS_DIR": str(tmp_path / "asterisk"),
        "ATS_MEDIA_DIR": str(tmp_path / "media"),
    }.items():
        monkeypatch.setenv(key, value)
    settings.cache_clear()
    old = now() - timedelta(days=60)
    audio = io.BytesIO()
    with wave.open(audio, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(b"\0\0" * 8000)
    config = settings()
    result = []
    with factory.begin() as db:
        for index, tenant in enumerate(tenants):
            contact = Contact(
                tenant_id=tenant,
                name="Клиент",
                phone=f"+7999000010{index}",
                created_at=old,
                last_activity_at=old,
            )
            campaign = Campaign(
                tenant_id=tenant,
                name="Готовая кампания",
                route="multicom_ami",
                status="completed",
                archived=True,
                idempotency_key="retention",
                request_hash="x",
                created_at=old,
            )
            contact_list = ContactList(tenant_id=tenant, name="Старая база", created_at=old)
            db.add_all([contact, campaign, contact_list])
            db.flush()
            db.add(ListMember(tenant_id=tenant, contact_id=contact.id, list_id=contact_list.id))
            item = CampaignItem(
                tenant_id=tenant, campaign_id=campaign.id, contact_id=contact.id, status="completed"
            )
            db.add(item)
            db.flush()
            attempt = Attempt(
                tenant_id=tenant,
                item_id=item.id,
                route="multicom_ami",
                status="completed",
                external_id=f"external-{index}",
                phone=contact.phone,
                contact_name=contact.name,
                created_at=old,
                updated_at=old,
                ended_at=old,
            )
            db.add(attempt)
            db.flush()
            queue = QueueEntry(tenant_id=tenant, attempt_id=attempt.id, status="completed")
            db.add_all(
                [
                    queue,
                    CallLeg(
                        tenant_id=tenant,
                        attempt_id=attempt.id,
                        role="customer",
                        phone=contact.phone,
                    ),
                    CallEvent(
                        tenant_id=tenant, attempt_id=attempt.id, event="completed", created_at=old
                    ),
                    AnswerDetection(
                        tenant_id=tenant,
                        attempt_id=attempt.id,
                        status="HUMAN",
                        endpoint="fixture",
                        parameters={},
                    ),
                ]
            )
            key = uuid5(attempt.id, "asterisk-recording").hex
            recording = Recording(
                tenant_id=tenant,
                attempt_id=attempt.id,
                storage_key=key,
                content_type="audio/wav",
                size_bytes=len(audio.getvalue()),
                created_at=old,
            )
            db.add(recording)
            db.flush()
            share = RecordingShare(
                tenant_id=tenant,
                recording_id=recording.id,
                token_hash=f"share-{index}",
                expires_at=now() + timedelta(days=1),
            )
            db.add(share)
            db.flush()
            path = Path(config.recordings_dir) / str(tenant) / key
            path.parent.mkdir(parents=True)
            path.write_bytes(audio.getvalue())
            source = Path(config.asterisk_recordings_dir) / f"{attempt.id}.wav"
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(audio.getvalue())
            os.utime(source, (old.timestamp(), old.timestamp()))
            media = Path(config.media_dir) / f"{attempt.id}.json"
            media.parent.mkdir(parents=True, exist_ok=True)
            media.write_text("{}")
            result.append(
                dict(
                    tenant=tenant,
                    contact=contact.id,
                    campaign=campaign.id,
                    item=item.id,
                    attempt=attempt.id,
                    recording=recording.id,
                    queue=queue.id,
                    share=share.id,
                    path=path,
                    source=source,
                    media=media,
                    list=contact_list.id,
                )
            )
    return result


def policy(factory, tenant, **values):
    with factory.begin() as db:
        row = db.scalar(select(RetentionPolicy).where(RetentionPolicy.tenant_id == tenant))
        if not row:
            row = RetentionPolicy(tenant_id=tenant)
            db.add(row)
        for name, value in values.items():
            setattr(row, name, value)
        row.last_run_at = None


def test_default_retention_is_unlimited_and_tenant_scoped(logged, stored, factory):
    result = logged.get(URL)
    assert result.status_code == 200
    assert result.json()["settings"] == dict(
        contacts_days=0,
        recordings_days=0,
        call_history_days=0,
        service_data_days=0,
        callback_affinity_days=7,
    )
    policy(factory, stored[0]["tenant"])
    run_due(factory)
    with factory() as db:
        for row in stored:
            assert (
                db.get(Contact, row["contact"])
                and db.get(Attempt, row["attempt"])
                and db.get(Recording, row["recording"])
            )
            assert row["path"].is_file() and row["source"].is_file()
    assert (
        logged.put(URL, json={"recordings_days": 30, "callback_affinity_days": 14}).status_code
        == 200
    )
    logged.post(
        "/api/v1/auth/login",
        json={"tenant_id": str(stored[1]["tenant"]), "login": "admin", "password": PASSWORD},
    )
    assert logged.get(URL).json()["settings"]["recordings_days"] == 0


@pytest.mark.parametrize(
    "body",
    [
        {"contacts_days": -1},
        {"call_history_days": 3651},
        {"recordings_days": 1.5},
        {"recordings_days": True},
        {"recordings_days": "30"},
        {"callback_affinity_days": 0},
        {"unexpected": 1},
    ],
)
def test_retention_rejects_invalid_values_without_saving(logged, factory, body):
    assert logged.put(URL, json=body).status_code == 422
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(RetentionPolicy)) == 0


def test_retention_requires_admin_and_csrf(logged, factory, tenants, password_hash):
    csrf = logged.headers.pop("X-CSRF-Token")
    assert logged.put(URL, json={}).status_code == 403
    logged.headers["X-CSRF-Token"] = csrf
    with factory.begin() as db:
        db.add(
            User(tenant_id=tenants[0], login="viewer", role="viewer", password_hash=password_hash)
        )
    logged.post(
        "/api/v1/auth/login",
        json={"tenant_id": str(tenants[0]), "login": "viewer", "password": PASSWORD},
    )
    logged.headers["X-CSRF-Token"] = logged.cookies["ats_csrf"]
    assert logged.get(URL).status_code == 403
    assert logged.put(URL, json={}).status_code == 403


def test_callback_duration_applies_to_new_and_live_affinities_without_reviving_old(
    logged, stored, factory
):
    own = stored[0]
    with factory.begin() as db:
        user = db.scalar(select(User).where(User.tenant_id == own["tenant"]))
        operator = Operator(tenant_id=own["tenant"], user_id=user.id)
        db.add(operator)
        db.flush()
        db.get(QueueEntry, own["queue"]).operator_id = operator.id
        attempt = db.get(Attempt, own["attempt"])
        remember_outbound(db, attempt, now() - timedelta(days=2))
        phone = attempt.phone
    assert logged.put(URL, json={"callback_affinity_days": 10}).status_code == 200
    with factory.begin() as db:
        affinity = db.get(CallbackAffinity, (own["tenant"], phone))
        assert affinity.expires_at - affinity.dialed_at == timedelta(days=10)
        remember_outbound(db, db.get(Attempt, own["attempt"]), now() - timedelta(days=1))
    assert logged.put(URL, json={"callback_affinity_days": 1}).status_code == 200
    assert logged.put(URL, json={"callback_affinity_days": 30}).status_code == 200
    with factory.begin() as db:
        affinity = db.get(CallbackAffinity, (own["tenant"], phone))
        assert affinity.expires_at < now()
        remember_outbound(db, db.get(Attempt, own["attempt"]), now())
        db.expire(affinity)
        assert affinity.expires_at - affinity.dialed_at == timedelta(days=30)


def test_audio_expiration_removes_files_and_links_without_removing_calls(stored, factory):
    own, other = stored
    policy(factory, own["tenant"], recordings_days=30)
    run_due(factory)
    with factory() as db:
        assert db.get(Recording, own["recording"]) is None
        assert db.get(RecordingShare, own["share"]) is None
        assert db.get(Attempt, own["attempt"]).recording_purged_at
        assert db.get(Recording, other["recording"])
        assert db.get(Attempt, other["attempt"])
    assert not own["path"].exists() and not own["source"].exists()
    assert other["path"].is_file() and other["source"].is_file()
    # Even if the source reappears, the media attacher must not restore expired audio.
    own["source"].write_bytes(other["path"].read_bytes())
    attach_recordings(factory)
    with factory() as db:
        assert db.get(Recording, own["recording"]) is None
        assert db.scalar(select(Recording.id).where(Recording.attempt_id == own["attempt"])) is None


def test_journal_and_audio_have_independent_retention(logged, stored, factory):
    own, other = stored
    policy(factory, own["tenant"], call_history_days=30, recordings_days=90)
    run_due(factory)
    with factory() as db:
        assert db.get(Attempt, own["attempt"]) is None
        record = db.get(Recording, own["recording"])
        assert record.attempt_id is None and record.source_attempt_id == own["attempt"]
        assert db.get(RecordingShare, own["share"])
        assert db.get(Attempt, other["attempt"])
        for model in (CallLeg, CallEvent, QueueEntry, AnswerDetection):
            assert db.scalar(select(model).where(model.tenant_id == own["tenant"])) is None
    assert own["path"].is_file() and not own["source"].exists() and not own["media"].exists()
    audio = logged.get(f"/api/v1/workspace/recordings/{own['recording']}?download=true")
    assert audio.status_code == 200 and str(own["attempt"]) in audio.headers["content-disposition"]
    with factory.begin() as db:
        db.get(Recording, own["recording"]).created_at = now() - timedelta(days=100)
    policy(factory, own["tenant"], call_history_days=30, recordings_days=90)
    run_due(factory)
    assert not own["path"].exists()
    assert logged.get(f"/api/v1/workspace/recordings/{own['recording']}").status_code == 404


def test_contact_expiration_keeps_independent_call_snapshots(stored, factory):
    own, other = stored
    with factory.begin() as db:
        call = db.get(Attempt, own["attempt"])
        call.phone, call.contact_name = "", ""
        db.add(
            InboundCall(
                tenant_id=own["tenant"],
                external_id="inbound-old",
                route="multicom_ami",
                phone="+79990000100",
                contact_id=own["contact"],
                status="completed",
                created_at=now() - timedelta(days=60),
                updated_at=now() - timedelta(days=60),
            )
        )
    policy(factory, own["tenant"], contacts_days=30)
    run_due(factory)
    with factory() as db:
        assert db.get(Contact, own["contact"]) is None
        assert db.get(ContactList, own["list"]) is None
        assert db.get(Contact, other["contact"])
        call = db.get(Attempt, own["attempt"])
        assert call.phone == "+79990000100" and call.contact_name == "Клиент"
        assert db.get(CampaignItem, own["item"]).contact_id is None
        incoming = db.scalar(select(InboundCall).where(InboundCall.external_id == "inbound-old"))
        assert incoming.contact_id is None and incoming.contact_snapshot["name"] == "Клиент"
        assert own["path"].is_file()


@pytest.mark.parametrize(
    "protection",
    ["active_call", "running_campaign", "paused_campaign", "crm_job", "acd_task", "inbox", "sync"],
)
def test_cleanup_preserves_live_calls_campaigns_and_unfinished_work(stored, factory, protection):
    own = stored[0]
    with factory.begin() as db:
        if protection == "active_call":
            db.get(Attempt, own["attempt"]).status = "unknown"
        if protection in {"running_campaign", "paused_campaign"}:
            db.get(Campaign, own["campaign"]).status = protection.split("_")[0]
        if protection == "crm_job":
            db.add(
                Outbox(
                    tenant_id=own["tenant"],
                    kind="crm",
                    status="pending",
                    dedupe_key="live",
                    payload={"attempt_id": str(own["attempt"])},
                    available_at=now() - timedelta(days=60),
                )
            )
        if protection == "acd_task":
            db.get(QueueEntry, own["queue"]).status = "accepted"
        if protection == "inbox":
            db.add(
                Inbox(
                    tenant_id=own["tenant"],
                    route="multicom_ami",
                    event_key="live",
                    external_id="external-0",
                    event="completed",
                    status="pending",
                    received_at=now() - timedelta(days=60),
                )
            )
        if protection == "sync":
            job = AmoSyncJob(tenant_id=own["tenant"], status="running")
            db.add(job)
            db.flush()
            db.add(
                AmoSyncItem(
                    tenant_id=own["tenant"],
                    job_id=job.id,
                    crm_contact_id=123,
                    contact_id=own["contact"],
                )
            )
    policy(factory, own["tenant"], contacts_days=30, recordings_days=30, call_history_days=30)
    run_due(factory)
    with factory() as db:
        assert db.get(Contact, own["contact"])
        # Contact synchronization blocks address-book deletion. It does not
        # require retaining completed call history or audio.
        if protection != "sync":
            assert db.get(Attempt, own["attempt"]) and db.get(Recording, own["recording"])
            assert own["path"].is_file() and own["source"].is_file()
        row = db.scalar(select(RetentionPolicy).where(RetentionPolicy.tenant_id == own["tenant"]))
        assert "error" not in row.last_result, row.last_result


def test_service_expiration_keeps_unfinished_work_and_business_audit(stored, factory):
    own = stored[0]
    old = now() - timedelta(days=60)
    with factory.begin() as db:
        for age in [old, now()]:
            db.add(
                RuntimeLog(
                    tenant_id=own["tenant"],
                    level="INFO",
                    component="test",
                    code="fixture",
                    created_at=age,
                )
            )
        for state in ["processed", "pending"]:
            db.add(
                Inbox(
                    tenant_id=own["tenant"],
                    route="multicom_ami",
                    event_key=state,
                    external_id="fixture",
                    event="completed",
                    status=state,
                    received_at=old,
                )
            )
        for state in ["done", "pending", "unknown"]:
            db.add(
                Outbox(
                    tenant_id=own["tenant"],
                    kind="crm",
                    dedupe_key=state,
                    payload={},
                    status=state,
                    available_at=old,
                )
            )
        for state in ["completed", "running"]:
            db.add(
                AmoSyncJob(tenant_id=own["tenant"], status=state, created_at=old, updated_at=old)
            )
        db.add(Audit(tenant_id=own["tenant"], action="number.complaint", created_at=old))
    policy(factory, own["tenant"], service_data_days=30)
    run_due(factory)
    with factory() as db:
        assert len(list(db.scalars(select(RuntimeLog)))) == 1
        assert [x.status for x in db.scalars(select(Inbox))] == ["pending"]
        assert {x.status for x in db.scalars(select(Outbox))} == {"pending", "unknown"}
        assert [x.status for x in db.scalars(select(AmoSyncJob))] == ["running"]
        assert db.scalar(select(Audit).where(Audit.action == "number.complaint"))


def test_database_rollback_leaves_audio_intact_without_cleanup_intents(stored, factory):
    own = stored[0]
    policy(factory, own["tenant"], recordings_days=30)
    with pytest.raises(RuntimeError), factory.begin() as db:
        row = db.scalar(select(RetentionPolicy).where(RetentionPolicy.tenant_id == own["tenant"]))
        cleanup_tenant(db, row)
        raise RuntimeError("rollback fixture")
    assert delete_files(factory) == 0
    with factory() as db:
        assert db.get(Recording, own["recording"]) and db.get(RecordingShare, own["share"])
        assert db.get(Attempt, own["attempt"]).recording_purged_at is None
    assert own["path"].is_file() and own["source"].is_file()


def test_file_cleanup_retries_errors_and_rejects_traversal_and_cross_tenant_sources(
    stored, factory, monkeypatch, tmp_path
):
    own, other = stored
    sentinel = tmp_path / "untouched"
    sentinel.write_text("keep")
    folder = Path(settings().recordings_dir) / str(own["tenant"])
    (folder / "symlink").symlink_to(sentinel)
    with factory.begin() as db:
        for tenant, kind, key in [
            (own["tenant"], "recording", own["path"].name),
            (own["tenant"], "recording", "../untouched"),
            (own["tenant"], "recording", "symlink"),
            (other["tenant"], "asterisk", other["source"].name),
        ]:
            db.add(StorageDeletion(tenant_id=tenant, kind=kind, storage_key=key))
    original = Path.unlink

    def deny(path, *args, **kwargs):
        if path == own["path"]:
            raise PermissionError("fixture")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", deny)
        assert delete_files(factory) == 0
    with factory.begin() as db:
        assert (
            len(list(db.scalars(select(StorageDeletion).where(StorageDeletion.last_error != ""))))
            == 4
        )
        for row in db.scalars(select(StorageDeletion)):
            row.available_at = now() - timedelta(seconds=1)
    assert delete_files(factory) == 1
    assert not own["path"].exists() and sentinel.read_text() == "keep" and other["source"].is_file()


def test_cleanup_is_bounded_and_resumes_backlogs_without_tight_loop(stored, factory, monkeypatch):
    from ats import retention

    own = stored[0]
    monkeypatch.setattr(retention, "BATCH_SIZE", 1)
    with factory.begin() as db:
        for _ in range(3):
            db.add(
                RuntimeLog(
                    tenant_id=own["tenant"],
                    level="INFO",
                    component="test",
                    code="old",
                    created_at=now() - timedelta(days=60),
                )
            )
    policy(factory, own["tenant"], service_data_days=30)
    run_due(factory)
    run_due(factory)
    with factory.begin() as db:
        assert db.scalar(select(func.count()).select_from(RuntimeLog)) == 2
        row = db.scalar(select(RetentionPolicy).where(RetentionPolicy.tenant_id == own["tenant"]))
        assert row.last_result["more"]
        row.last_run_at = now() - timedelta(minutes=2)
    run_due(factory)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(RuntimeLog)) == 1


def test_terminal_crm_failure_does_not_hold_expired_history_forever(stored, factory):
    own = stored[0]
    with factory.begin() as db:
        db.add(
            Outbox(
                tenant_id=own["tenant"],
                kind="crm",
                status="dead",
                last_error="crm_disabled",
                dedupe_key="disabled-crm",
                payload={"attempt_id": str(own["attempt"])},
                available_at=now() - timedelta(days=60),
            )
        )
    policy(factory, own["tenant"], recordings_days=30, call_history_days=30, service_data_days=30)
    run_due(factory)
    with factory() as db:
        assert db.get(Attempt, own["attempt"]) is None
        assert db.get(Recording, own["recording"]) is None
        assert db.scalar(select(Outbox).where(Outbox.dedupe_key == "disabled-crm")) is None
    assert not own["path"].exists()


def test_finished_campaign_metadata_expires_only_after_its_history(stored, factory):
    own = stored[0]
    with factory.begin() as db:
        call = WidgetCall(
            tenant_id=own["tenant"],
            campaign_id=own["campaign"],
            client_request_id=uuid4(),
            request_hash="fixture",
            mode="forward",
            operator_token="fixture",
            created_at=now() - timedelta(days=60),
            expires_at=now() - timedelta(days=59),
            crm_context={"contact_name": "Клиент", "phone": "+79990000100"},
        )
        db.add(call)
        db.flush()
        widget_id = call.id
    policy(factory, own["tenant"], service_data_days=30)
    run_due(factory)
    with factory() as db:
        assert db.get(Campaign, own["campaign"]) and db.get(WidgetCall, widget_id)
    policy(factory, own["tenant"], service_data_days=30, call_history_days=30)
    run_due(factory)
    with factory() as db:
        assert db.get(Campaign, own["campaign"]) is None
        assert db.get(WidgetCall, widget_id) is None
        assert db.get(Campaign, stored[1]["campaign"])
