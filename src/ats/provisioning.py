"""Seed one dedicated customer deployment without resetting existing credentials."""

import argparse
import json
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select, text

from ats.db import session_factory
from ats.models import Audit, CallerNumber, Operator, Tenant, User
from ats.schemas import phone_e164
from ats.security import hasher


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
    numbers = [phone_e164(value) for value in command.numbers]
    if len(set(numbers)) != len(numbers):
        raise ValueError("Duplicate phone numbers")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", required=True, type=Path)
    args = parser.parse_args()
    try:
        path = args.seed
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise ValueError("Seed file must be private and regular")
        command = CustomerSeed.model_validate_json(path.read_bytes())
        report = provision(session_factory(), command)
    except Exception as exc:
        raise SystemExit(
            f"Customer initialization failed ({type(exc).__name__}); no secrets were printed"
        ) from None
    print(json.dumps(report))


if __name__ == "__main__":
    main()
