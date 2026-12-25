import threading
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker

from ats import workers
from ats.models import Attempt, Inbox, Tenant
from ats.workers import Worker


@pytest.fixture
def observed(factory, prepared, tenants):
    worker = Worker(factory)
    worker.schedule()
    with factory.begin() as db:
        attempt = db.scalar(select(Attempt))
        attempt.channel = "Local/observed-fixture;1"
        attempt.external_id = str(attempt.id)
        return worker, tenants[0], attempt.id


def hangup_frame():
    return {"Event": "Hangup", "Channel": "Local/observed-fixture;1",
            "Uniqueid": "fixture.1", "Cause": "16"}


@pytest.mark.parametrize("kind", ["Hangup", "UserEvent"])
def test_ami_events_wait_for_allocation_without_locking_its_attempt(factory, observed, kind):
    """Reproduce the Tenant/Attempt cycle with two real PostgreSQL sessions."""
    _, tenant_id, attempt_id = observed
    name = f"ami-lock-fixture-{uuid4()}"
    engine = create_engine(factory.kw["bind"].url, connect_args={
        "application_name": name, "options": "-c statement_timeout=5000",
    })
    worker = Worker(sessionmaker(engine, expire_on_commit=False))
    frame = hangup_frame() if kind == "Hangup" else {
        "Event": "UserEvent", "UserEvent": "ATSCall", "AttemptID": str(attempt_id),
        "State": "answered", "Channel": "Local/observed-fixture;1",
    }
    reader = threading.Thread(target=worker.ami_event, args=(frame,), daemon=True)
    try:
        with factory.begin() as allocator:
            allocator.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
            reader.start()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                with factory() as observer:
                    blocked = observer.scalar(text(
                        "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                        "WHERE application_name=:name AND wait_event_type='Lock')"
                    ), {"name": name})
                if blocked:
                    break
                time.sleep(0.01)
            assert blocked, "AMI event must wait for the in-flight allocation transaction"
            # With the old order AMI owns this row while waiting for Tenant's
            # FK lock, preventing the allocator from completing its own work.
            assert allocator.scalar(select(Attempt).where(
                Attempt.id == attempt_id,
            ).with_for_update(nowait=True)) is not None
        reader.join(timeout=5)
        assert not reader.is_alive()
        worker.ami_event(frame)
        with factory() as db:
            assert db.scalar(select(func.count()).select_from(Inbox)) == 1
    finally:
        if reader.ident is not None:
            reader.join(timeout=5)
        engine.dispose()


@pytest.mark.parametrize("sqlstate,failures,expected", [
    ("40P01", 1, 2), ("40001", 1, 2), ("40P01", 5, 3), ("23514", 5, 1),
])
def test_ami_retries_only_rolled_back_transactions_and_keeps_events_idempotent(
    factory, observed, monkeypatch, caplog, sqlstate, failures, expected,
):
    worker, _, _ = observed
    ingest = workers.ingest
    invocations = []

    def fail_transaction(db, *args, **kwargs):
        invocations.append(None)
        ingest(db, *args, **kwargs)
        if len(invocations) <= failures:
            db.execute(text(
                "DO $$ BEGIN RAISE EXCEPTION 'fixture-private-database-value' "
                f"USING ERRCODE='{sqlstate}'; END $$"
            ))

    monkeypatch.setattr(workers, "ingest", fail_transaction)
    worker.ami_event(hangup_frame())
    assert len(invocations) == expected
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Inbox)) == int(failures == 1)
    assert "fixture-private-database-value" not in caplog.text
    assert "INSERT INTO" not in caplog.text and "parameters" not in caplog.text
    monkeypatch.setattr(workers, "ingest", ingest)
    worker.ami_event(hangup_frame())
    worker.ami_event(hangup_frame())
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Inbox)) == 1


def test_inbox_processing_defers_a_busy_tenant_without_owning_its_attempt(factory, observed):
    worker, tenant_id, attempt_id = observed
    with factory.begin() as db:
        db.add(Inbox(
            tenant_id=tenant_id, route="multicom_ami", event_key="fixture-inbox-answer",
            external_id=str(attempt_id), event="answered",
        ))
    processor = threading.Thread(target=worker.inbox, daemon=True)
    try:
        with factory.begin() as allocator:
            allocator.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
            processor.start()
            processor.join(timeout=3)
            assert not processor.is_alive(), "Inbox must defer a tenant currently allocating a call"
            assert allocator.scalar(select(Attempt).where(
                Attempt.id == attempt_id,
            ).with_for_update(nowait=True)) is not None
            with factory() as db:
                assert db.scalar(select(Inbox)).status == "pending"
                assert db.get(Attempt, attempt_id).status == "prepared"
        worker.inbox()
        with factory() as db:
            assert db.scalar(select(Inbox)).status == "processed"
            assert db.get(Attempt, attempt_id).status == "answered"
    finally:
        if processor.ident is not None:
            processor.join(timeout=5)
