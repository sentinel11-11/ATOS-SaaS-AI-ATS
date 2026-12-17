import runpy
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select

from ats.adapters import Retryable
from ats.models import Audit, InboundCall, InboundCallback, Operator, Outbox, User, now

reconcile = runpy.run_path(str(Path(__file__).parents[1] / "scripts/reconcile-inbound-call.py"))["reconcile"]


class Driver:
    def __init__(self, snapshots=None, before=None):
        self.snapshots = iter(snapshots or [[], []])
        self.before = before

    def channels(self):
        if self.before:
            callback, self.before = self.before, None
            callback()
        result = next(self.snapshots)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def orphan(factory, tenants):
    with factory.begin() as db:
        user = User(tenant_id=tenants[0], login="inbound-recovery", role="operator", password_hash="fixture")
        db.add(user)
        db.flush()
        operator = Operator(tenant_id=tenants[0], user_id=user.id, name="Fixture operator", extension="704", status="busy")
        db.add(operator)
        call = InboundCall(tenant_id=tenants[0], external_id="fixture.inbound", route="multicom_ami",
                           phone="+79990000101", destination="89990001001", status="ringing",
                           created_at=now()-timedelta(minutes=5), updated_at=now()-timedelta(minutes=5))
        db.add(call)
        db.flush()
        db.add(InboundCallback(inbound_id=call.id, tenant_id=tenants[0], operator_id=operator.id,
                              caller_number="", expires_at=now()+timedelta(minutes=1)))
        return {"id": call.id, "tenant": tenants[0], "operator": operator.id}


def test_inbound_inspection_does_not_change_records(factory, orphan):
    assert reconcile(factory, orphan["tenant"], orphan["id"], Driver())["state"] == "orphan_candidate"
    with factory() as db:
        assert db.get(InboundCall, orphan["id"]).status == "ringing"
        assert db.get(InboundCallback, orphan["id"]).released_at is None
        assert db.get(Operator, orphan["operator"]).status == "busy"
        assert db.scalar(select(func.count()).select_from(Outbox)) == 0


@pytest.mark.parametrize("route", ["reserved", "released", "none"])
def test_reconcile_one_orphan_preserves_history_and_is_idempotent(factory, orphan, route):
    with factory.begin() as db:
        saved = db.get(InboundCallback, orphan["id"])
        if route == "none":
            db.delete(saved)
        elif route == "released":
            saved.released_at = now()-timedelta(minutes=1)
        untouched = InboundCall(tenant_id=orphan["tenant"], external_id="other.inbound", route="multicom_ami",
                                phone="+79990000102", destination="89990001001", status="ringing")
        db.add(untouched)
        db.flush()
        other_id = untouched.id
    result = reconcile(factory, orphan["tenant"], orphan["id"], Driver(), apply=True)
    assert result == {"state": "terminal", "status": "failed"}
    assert reconcile(factory, orphan["tenant"], orphan["id"], Driver(), apply=True) == result
    with factory() as db:
        call = db.get(InboundCall, orphan["id"])
        assert call.status == "failed" and call.duration_seconds == 0 and call.external_id == "fixture.inbound"
        assert db.get(InboundCall, other_id).status == "ringing"
        assert db.scalar(select(func.count()).select_from(Outbox).where(Outbox.dedupe_key == f"crm-inbound:{call.id}")) == 1
        assert db.scalar(select(func.count()).select_from(Audit).where(Audit.action == "inbound.channels_reconciled")) == 1
        if route == "reserved":
            assert db.get(InboundCallback, orphan["id"]).released_at
            assert db.get(Operator, orphan["operator"]).status == "free"


@pytest.mark.parametrize("snapshots", [[[{}]], [[], [{}]], [Retryable("ami_channel_snapshot_incomplete")]])
def test_live_or_incomplete_pbx_evidence_never_closes_a_record(factory, orphan, snapshots):
    if isinstance(snapshots[0], Exception):
        with pytest.raises(Retryable):
            reconcile(factory, orphan["tenant"], orphan["id"], Driver(snapshots), apply=True)
    else:
        assert reconcile(factory, orphan["tenant"], orphan["id"], Driver(snapshots), apply=True)["state"] == "pbx_active"
    with factory() as db:
        assert db.get(InboundCall, orphan["id"]).status == "ringing"
        assert db.get(InboundCallback, orphan["id"]).released_at is None


@pytest.mark.parametrize("answered", [False, True])
def test_a_recent_or_answered_call_is_not_rewritten(factory, orphan, answered):
    with factory.begin() as db:
        if answered:
            db.get(InboundCallback, orphan["id"]).answered_at = now()-timedelta(minutes=1)
        else:
            db.get(InboundCall, orphan["id"]).updated_at = now()
    assert reconcile(factory, orphan["tenant"], orphan["id"], Driver(), apply=True)["state"] == (
        "answer_evidence_required" if answered else "settling")
    with factory() as db:
        assert db.get(InboundCall, orphan["id"]).status == "ringing"


def test_events_received_during_the_ami_snapshot_prevent_cleanup(factory, orphan):
    def change():
        with factory.begin() as db:
            db.get(InboundCall, orphan["id"]).updated_at = now()
    assert reconcile(factory, orphan["tenant"], orphan["id"], Driver(before=change), apply=True)["state"] == "call_changed"
    with factory() as db:
        assert db.get(InboundCallback, orphan["id"]).released_at is None


def test_another_inbound_reservation_keeps_its_operator_busy(factory, orphan):
    with factory.begin() as db:
        other = InboundCall(tenant_id=orphan["tenant"], external_id="another-reservation", route="multicom_ami",
                            phone="+79990000102", destination="89990001001", status="ringing")
        db.add(other)
        db.flush()
        db.add(InboundCallback(inbound_id=other.id, tenant_id=orphan["tenant"], operator_id=orphan["operator"],
                              caller_number="", expires_at=now()+timedelta(minutes=1)))
    reconcile(factory, orphan["tenant"], orphan["id"], Driver(), apply=True)
    with factory() as db:
        assert db.get(Operator, orphan["operator"]).status == "busy"


def test_reconciliation_is_tenant_scoped(factory, tenants, orphan):
    from ats.domain import Problem

    with pytest.raises(Problem):
        reconcile(factory, tenants[1], orphan["id"], Driver(), apply=True)


@pytest.mark.parametrize("apply", [False, True])
def test_cli_uses_complete_ami_without_exposing_credentials(factory, provider_config, orphan, tmp_path, apply):
    env_file = tmp_path / "empty.env"
    env_file.write_text("")
    command = [sys.executable, "scripts/reconcile-inbound-call.py", "--env-file", str(env_file),
               "--inbound-call-id", str(orphan["id"])[:8]]
    result = subprocess.run(command + (["--apply"] if apply else []), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout+result.stderr
    assert ("terminal" if apply else "orphan_candidate") in result.stdout and "fixture-secret" not in result.stdout+result.stderr
    with factory() as db:
        assert db.get(InboundCall, orphan["id"]).status == ("failed" if apply else "ringing")
