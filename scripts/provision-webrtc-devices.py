"""Run as ats-beta. Export private browser devices for the root Asterisk installer."""

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import select, text


def provision(db, tenant_id):
    from ats.models import Operator, Tenant, User
    from ats.webrtc import password_for, provision_devices

    db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
    operators = db.scalars(select(Operator).join(User, User.id == Operator.user_id).where(
        Operator.tenant_id == tenant_id, User.active, ~User.archived, User.role == "operator",
    ).order_by(Operator.extension)).all()
    devices = []
    for operator in operators:
        for device in provision_devices(db, operator):
            devices.append({"endpoint": device.endpoint, "username": device.username,
                            "password": password_for(device)})
    return devices


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path("/etc/ats-beta/ats.env"))
    parser.add_argument("--private-output", type=Path, required=True)
    parser.add_argument("--allow-empty", action="store_true")
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("Run this helper as ats-beta, through install-widget-webrtc.py")
    try:
        export(args)
    except Exception as exc:
        # Exception messages/tracebacks can contain a DSN or encrypted profile.
        # The parent installer may relay only this fixed diagnostic grammar.
        stage = getattr(args, "stage", "configuration")
        detail = type(exc).__name__
        if isinstance(exc, OSError) and exc.errno is not None:
            detail += f", errno={exc.errno}"
        print(f"WebRTC device export failed: {stage} ({detail}).", file=sys.stderr)
        raise SystemExit(1) from None


def export(args):
    args.stage = "configuration"
    load_dotenv(args.env_file, override=True, interpolate=False)
    from ats.config import settings
    from ats.db import SCHEMA_REVISION, session_factory

    config = settings()
    if not config.amo_tenant_id or config.amo_tenant_id != config.telephony_tenant_id:
        raise ValueError("tenant_binding")
    args.stage = "database"
    with session_factory()() as db:
        if db.scalar(text("SELECT version_num FROM alembic_version")) != SCHEMA_REVISION:
            raise ValueError("schema_revision")
        args.stage = "devices"
        devices = provision(db, config.amo_tenant_id)
        if not devices and not args.allow_empty:
            raise ValueError("no_active_operators")
        # The directory is private and controlled by the parent installer. Never print secrets.
        args.stage = "private_output"
        descriptor = os.open(args.private_output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "w") as output:
                json.dump(devices, output)
                output.flush()
                os.fsync(output.fileno())
            args.stage = "commit"
            db.commit()
        except Exception:
            args.private_output.unlink(missing_ok=True)
            raise
    print(f"Prepared {len(devices)} private browser devices. No calls placed.")


if __name__ == "__main__":
    main()
