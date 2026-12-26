"""Reconcile unanswered Multicom calls without sending any call-control commands."""

from datetime import timedelta

from sqlalchemy import or_, select, text

from ats.inbound import ingest_inbound
from ats.inbound_callback import release_route
from ats.models import Audit, InboundCall, InboundCallback, Tenant, now
from ats.repositories import TenantRepository

SETTLE = timedelta(seconds=45)


def _version(call, route):
    return (call.route, call.external_id, call.status, call.updated_at, call.duration_seconds,
            (route.operator_id, route.answered_at, route.released_at, route.expires_at) if route else None)


def _eligible(call, route):
    return (call.route == "multicom_ami" and call.status == "ringing" and not call.duration_seconds
            and not (route and route.answered_at))


def _finish(factory, tenant_id, inbound_id, version):
    # Both AMI queries have finished. The AMI reader may itself need the tenant
    # lock to persist a new answer, so never wait for the socket under that lock.
    with factory.begin() as db:
        db.execute(text("SET LOCAL lock_timeout = '350ms'"))
        db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
        call = TenantRepository(db, tenant_id).get(InboundCall, inbound_id, lock=True)
        route = db.get(InboundCallback, inbound_id, with_for_update=True)
        if _version(call, route) != version or not _eligible(call, route):
            return {"state": "call_changed", "status": call.status}
        if route:
            release_route(db, route, hangup=True)
        else:
            ingest_inbound(db, tenant_id, call.route, call.external_id, call.phone, call.destination, "failed")
        db.add(Audit(tenant_id=tenant_id, actor_id=None, entity_id=inbound_id,
                     action="inbound.channels_reconciled"))
    return {"state": "terminal", "status": "failed"}


def reconcile(factory, tenant_id, inbound_id, driver, *, apply=False):
    """Manual repair of exactly one call, with two complete empty PBX snapshots."""
    with factory() as db:
        call = TenantRepository(db, tenant_id).get(InboundCall, inbound_id)
        if call.status in {"completed", "failed"}:
            return {"state": "terminal", "status": call.status}
        route = db.get(InboundCallback, inbound_id)
        if not _eligible(call, route):
            return {"state": "answer_evidence_required", "status": call.status}
        if call.updated_at > now() - SETTLE:
            return {"state": "settling", "status": call.status}
        version = _version(call, route)
    if driver.channels() != [] or driver.channels() != []:
        return {"state": "pbx_active"}
    if not apply:
        return {"state": "orphan_candidate", "status": "ringing"}
    return _finish(factory, tenant_id, inbound_id, version)


def sweep(factory, tenant_id, driver, previous, *, connection=None):
    """One bounded sample per tick. No closure until two consecutive idle ticks."""
    timestamp = now()
    with factory() as db:
        pairs = db.execute(select(InboundCall, InboundCallback).outerjoin(
            InboundCallback, (InboundCallback.inbound_id == InboundCall.id)
            & (InboundCallback.tenant_id == InboundCall.tenant_id)
        ).where(
            InboundCall.tenant_id == tenant_id, InboundCall.route == "multicom_ami",
            InboundCall.status == "ringing", InboundCall.duration_seconds == 0,
            InboundCall.updated_at <= timestamp - SETTLE, InboundCallback.answered_at.is_(None),
            or_(InboundCallback.inbound_id.is_(None),
                InboundCallback.released_at <= timestamp - SETTLE,
                InboundCallback.expires_at <= timestamp),
        ).order_by(InboundCall.updated_at, InboundCall.id).limit(20))
        candidates = {call.id: _version(call, route) for call, route in pairs}
    if not candidates or driver.channels() != []:
        return {}, 0
    if connection is not None and driver.sock is not connection:
        return {}, 0
    count = 0
    pending = {}
    for ident, version in candidates.items():
        if previous.get(ident) != version:
            pending[ident] = version
        elif _finish(factory, tenant_id, ident, version)["state"] == "terminal":
            count += 1
    return pending, count
