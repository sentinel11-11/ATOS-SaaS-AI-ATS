"""Seed one dedicated customer deployment without resetting existing credentials."""

import argparse
import json
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select, text

from ats.db import session_factory
from ats.domain import Problem
from ats.models import Audit, CallerNumber, Operator, Tenant, User
from ats.security import hasher
from ats.workspace_schemas import MulticomNumberImport


class OperatorSeed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=120)
    login: str = Field(pattern=r"^operator[0-9]{3,8}$")
    extension: str = Field(pattern=r"^[0-9]{3,8}$")
    password: SecretStr = Field(min_length=12, max_length=128)
    sip_password: SecretStr = Field(min_length=12, max_length=128)


class CustomerSeed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: UUID
    customer_name: str = Field(min_length=1, max_length=120)
    url: str
    channels: int = Field(ge=1, le=100)
    admin_login: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,120}$")
    admin_password: SecretStr = Field(min_length=12, max_length=128)
    numbers: list[str] = Field(min_length=1, max_length=100)
    operators: list[OperatorSeed] = Field(max_length=100)


def provision(factory, command):
    # The pool uses ten-digit DIDs, matching the mcm-cli-<DID> PJSIP endpoints.
    # Customer/contact phones separately use E.164.
    numbers = MulticomNumberImport(numbers=command.numbers).numbers
    if len({item.extension for item in command.operators}) != len(command.operators):
        raise ValueError("Duplicate operator extensions")
    with factory.begin() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(17420, 1)"))
        existing = list(db.scalars(select(Tenant).with_for_update()))
        if existing:
            marker = db.scalar(
                select(Audit.id).where(
                    Audit.tenant_id == command.tenant_id,
                    Audit.action == "deployment.initialized",
                    Audit.entity_id == command.tenant_id,
                )
            )
            if len(existing) == 1 and existing[0].id == command.tenant_id and marker:
                return {"tenant_id": str(command.tenant_id), "already_initialized": True}
            raise ValueError(
                "Dedicated deployment requires an empty database or its own initialization marker"
            )
        tenant = Tenant(
            id=command.tenant_id,
            name=command.customer_name,
            max_channels=command.channels,
            daily_limit=10000,
        )
        db.add(tenant)
        db.flush()
        db.add(
            User(
                tenant_id=tenant.id,
                login=command.admin_login,
                password_hash=hasher.hash(command.admin_password.get_secret_value()),
                role="admin",
            )
        )
        for value in numbers:
            db.add(
                CallerNumber(
                    tenant_id=tenant.id,
                    phone=value,
                    label="Мультиком",
                    provider="multicom_ami",
                    verified=True,
                    enabled=True,
                    enabled_outgoing=True,
                )
            )
        for operator in command.operators:
            user = User(
                tenant_id=tenant.id,
                login=operator.login,
                password_hash=hasher.hash(operator.password.get_secret_value()),
                role="operator",
            )
            db.add(user)
            db.flush()
            db.add(
                Operator(
                    tenant_id=tenant.id,
                    user_id=user.id,
                    name=operator.name,
                    extension=operator.extension,
                    connection_method="sip",
                    status="break",
                )
            )
        db.add(
            Audit(
                tenant_id=tenant.id,
                actor_id=None,
                entity_id=tenant.id,
                action="deployment.initialized",
            )
        )
    return {
        "tenant_id": str(command.tenant_id),
        "numbers": len(numbers),
        "operators": len(command.operators),
    }


def repair_caller_pool(factory, tenant_id):
    """Repair a seeded customer's pool without changing call history or row IDs."""
    from ats.inbound_callback import active_channel_units

    with factory.begin() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
        marker = db.scalar(select(Audit.id).where(
            Audit.tenant_id == tenant_id, Audit.entity_id == tenant_id,
            Audit.action == "deployment.initialized",
        ))
        if not tenant or not marker:
            raise Problem(409, "caller_pool_repair_requires_customer_deployment")
        if active_channel_units(db, tenant_id):
            raise Problem(409, "caller_pool_repair_requires_idle")
        rows = list(db.scalars(select(CallerNumber).where(
            CallerNumber.tenant_id == tenant_id,
        ).order_by(CallerNumber.id).with_for_update()))
        multicom = [row for row in rows if row.provider == "multicom_ami"]
        if not multicom:
            raise Problem(409, "caller_pool_repair_no_multicom_numbers")
        try:
            normalized = MulticomNumberImport(numbers=[row.phone for row in multicom]).numbers
        except ValueError:
            raise Problem(409, "caller_pool_repair_invalid_or_duplicate_numbers") from None
        targets = set(normalized)
        if any(row.provider != "multicom_ami" and row.phone in targets for row in rows):
            raise Problem(409, "caller_pool_repair_duplicate_numbers")
        changed = 0
        for row, phone in zip(multicom, normalized, strict=True):
            if row.phone == phone:
                continue
            row.phone = phone
            db.add(Audit(
                tenant_id=tenant_id, actor_id=None, entity_id=row.id,
                action="deployment.caller_pool_normalized",
            ))
            changed += 1
    return {"tenant_id": str(tenant_id), "numbers": len(multicom), "normalized": changed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--seed", type=Path)
    mode.add_argument("--repair-caller-pool", type=UUID, metavar="TENANT_ID")
    args = parser.parse_args()
    try:
        if args.repair_caller_pool:
            report = repair_caller_pool(session_factory(), args.repair_caller_pool)
        else:
            path = args.seed
            if path.is_symlink() or path.stat().st_mode & 0o077:
                raise ValueError("Seed file must be private and regular")
            command = CustomerSeed.model_validate_json(path.read_bytes())
            report = provision(session_factory(), command)
    except Problem as exc:
        raise SystemExit(exc.code) from None
    except Exception as exc:
        raise SystemExit(
            f"Customer initialization failed ({type(exc).__name__}); no secrets were printed"
        ) from None
    print(json.dumps(report))


if __name__ == "__main__":
    main()
