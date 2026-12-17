"""Inspect one stale ringing inbound call; close it only after complete empty AMI snapshots."""

import argparse
import json
import os
import re
from datetime import timedelta
from pathlib import Path


def reconcile(factory, tenant_id, inbound_id, driver, *, apply=False):
    from sqlalchemy import select

    from ats.inbound import ingest_inbound
    from ats.inbound_callback import release_route
    from ats.models import Audit, InboundCall, InboundCallback, Tenant, now
    from ats.repositories import TenantRepository

    with factory() as db:
        call = TenantRepository(db, tenant_id).get(InboundCall, inbound_id)
        if call.status in {"completed", "failed"}:
            return {"state": "terminal", "status": call.status}
        route = db.get(InboundCallback, inbound_id)
        if call.route != "multicom_ami" or call.status != "ringing" or route and route.answered_at:
            return {"state": "answer_evidence_required", "status": call.status}
        if call.updated_at > now() - timedelta(seconds=45):
            return {"state": "settling", "status": call.status}
        version = (call.status, call.updated_at, call.external_id)
    # Conservative: this repair never hangs up channels and requires the whole
    # PBX to be idle. Failed/incomplete AMI snapshots propagate without writes.
    if driver.channels():
        return {"state": "pbx_active"}
    if not apply:
        return {"state": "pbx_active" if driver.channels() else "orphan_candidate", "status": "ringing"}
    with factory.begin() as db:
        db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
        call = TenantRepository(db, tenant_id).get(InboundCall, inbound_id, lock=True)
        route = db.get(InboundCallback, inbound_id)
        if (call.status, call.updated_at, call.external_id) != version or route and route.answered_at:
            return {"state": "call_changed", "status": call.status}
        if driver.channels():
            return {"state": "pbx_active"}
        if route:
            release_route(db, route, hangup=True)
        ingest_inbound(db, tenant_id, call.route, call.external_id, call.phone, call.destination, "failed", 0)
        db.add(Audit(tenant_id=tenant_id, actor_id=None, entity_id=inbound_id,
                     action="inbound.channels_reconciled"))
    return {"state": "terminal", "status": "failed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inbound-call-id", required=True, help="Full UUID or unique prefix of at least eight hex characters")
    parser.add_argument("--apply", action="store_true", help="Close this stale ringing record if the PBX is idle")
    parser.add_argument("--env-file", type=Path, default=Path("/etc/ats-beta/ats.env"))
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{8}[0-9a-f-]{0,28}", args.inbound_call_id):
        parser.error("Use a UUID or its unique prefix of at least eight characters")
    os.chdir(Path(__file__).resolve().parents[1])
    from dotenv import load_dotenv

    load_dotenv(args.env_file, override=True, interpolate=False)
    from sqlalchemy import String, cast, select
    from sqlalchemy.exc import SQLAlchemyError

    from ats.adapters import AMI, DeliveryUnknown, Rejected, Retryable
    from ats.config import settings
    from ats.connections import settings_for_tenant
    from ats.db import session_factory
    from ats.domain import Problem
    from ats.models import InboundCall

    driver = None
    try:
        tenant_id, factory = settings().telephony_tenant_id, session_factory()
        if not tenant_id:
            parser.error("Configure the telephony tenant first")
        with factory() as db:
            calls = db.scalars(select(InboundCall).where(
                InboundCall.tenant_id == tenant_id, cast(InboundCall.id, String).startswith(args.inbound_call_id),
            )).all()
            if len(calls) != 1:
                parser.error("The prefix must identify exactly one incoming call in this tenant")
            inbound_id = calls[0].id
            config = settings_for_tenant(db, tenant_id)
        driver = AMI(config, lambda _frame: None)
        driver.connect()
        result = reconcile(factory, tenant_id, inbound_id, driver, apply=args.apply)
        print(json.dumps({"inbound_call_id": str(inbound_id), **result}))
        if args.apply and result["state"] != "terminal":
            parser.exit(1, "No call record was changed. Finish calls or obtain complete evidence, then retry.\n")
    except (Rejected, Retryable, DeliveryUnknown, Problem) as exc:
        parser.exit(1, f"No call record was changed: {exc.code}\n")
    except SQLAlchemyError:
        parser.exit(1, "Database reconciliation failed; changes were rolled back.\n")
    finally:
        if driver:
            driver.close()


if __name__ == "__main__":
    main()
