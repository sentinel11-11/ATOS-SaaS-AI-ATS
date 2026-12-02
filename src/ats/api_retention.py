"""Administrator-only storage policy and cleanup status."""

from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, update

from ats.db import session
from ats.models import CallbackAffinity, RetentionPolicy, StorageDeletion, Tenant, now
from ats.retention import RetentionSettings, get_policy
from ats.security import admin
from ats.workspace_service import audit

router = APIRouter(prefix="/api/v1/workspace/settings", tags=["data retention"])


def response(db, tenant_id):
    row = db.scalar(select(RetentionPolicy).where(RetentionPolicy.tenant_id == tenant_id))
    pending, failed = db.execute(
        select(
            func.count(StorageDeletion.id),
            func.count(StorageDeletion.id).filter(StorageDeletion.last_error != ""),
        ).where(StorageDeletion.tenant_id == tenant_id)
    ).one()
    return {
        "settings": get_policy(db, tenant_id).model_dump(),
        "last_run_at": row.last_run_at if row else None,
        "last_result": row.last_result if row else {},
        "pending_file_deletions": pending,
        "failed_file_deletions": failed,
    }


@router.get("/retention")
def read_retention(p=Depends(admin), db=Depends(session)):
    return response(db, p.tenant_id)


@router.put("/retention")
def save_retention(data: RetentionSettings, p=Depends(admin), db=Depends(session)):
    db.scalar(select(Tenant.id).where(Tenant.id == p.tenant_id).with_for_update())
    row = db.scalar(
        select(RetentionPolicy).where(RetentionPolicy.tenant_id == p.tenant_id).with_for_update()
    )
    old_days = row.callback_affinity_days if row else 7
    old_values = get_policy(db, p.tenant_id).model_dump()
    if row is None:
        row = RetentionPolicy(tenant_id=p.tenant_id)
        db.add(row)
    for key, value in data.model_dump().items():
        setattr(row, key, value)
    if data.model_dump() != old_values:
        # A minute-bounded scheduler pass applies the new policy in the background.
        row.last_run_at = None
    if old_days != data.callback_affinity_days:
        db.execute(
            update(CallbackAffinity)
            .where(
                CallbackAffinity.tenant_id == p.tenant_id,
                CallbackAffinity.expires_at > now(),
            )
            .values(
                expires_at=CallbackAffinity.dialed_at + timedelta(days=data.callback_affinity_days)
            )
        )
    db.flush()
    audit(db, p, "settings.retention_updated", row.id)
    db.commit()
    return response(db, p.tenant_id)
