"""Exercise the actual Alembic chain against populated 0001 schema, not just create_all."""

import os
import subprocess
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def test_upgrade_preserves_beta_contacts_and_calls(factory):
    base = make_url(os.environ["ATS_TEST_DATABASE_URL"])
    name = "ats_test_upgrade_" + uuid.uuid4().hex[:12]
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as db:
        db.execute(text(f'CREATE DATABASE "{name}"'))
    engine = create_engine(base.set(database=name))
    env = {
        **os.environ,
        "ATS_DATABASE_URL": base.set(database=name).render_as_string(hide_password=False),
    }
    try:
        subprocess.run(
            [".venv/bin/alembic", "upgrade", "0001"], env=env, check=True, capture_output=True
        )
        tid, cid, camp, item, attempt = [uuid.uuid4() for _ in range(5)]
        with engine.begin() as db:
            db.execute(
                text("INSERT INTO tenants VALUES (:id,'Upgrade test',3,30,'Europe/Moscow')"),
                {"id": tid},
            )
            db.execute(
                text(
                    "INSERT INTO contacts(id,tenant_id,name,phone,consent,consent_source,blocked,created_at) VALUES(:id,:tid,'Original','+79990000101',true,'written',false,now())"
                ),
                {"id": cid, "tid": tid},
            )
            db.execute(
                text(
                    "INSERT INTO campaigns(id,tenant_id,name,route,status,max_channels,window_start,window_end,idempotency_key,request_hash,created_at) VALUES(:id,:tid,'Original campaign','sim','paused',1,0,24,'upgrade-key','hash',now())"
                ),
                {"id": camp, "tid": tid},
            )
            db.execute(
                text(
                    "INSERT INTO campaign_items(id,tenant_id,campaign_id,contact_id,status) VALUES(:id,:tid,:campaign,:contact,'completed')"
                ),
                {"id": item, "tid": tid, "campaign": camp, "contact": cid},
            )
            db.execute(
                text(
                    "INSERT INTO call_attempts(id,tenant_id,item_id,route,status,reason,created_at,updated_at) VALUES(:id,:tid,:item,'sim','completed','',now(),now())"
                ),
                {"id": attempt, "tid": tid, "item": item},
            )
        subprocess.run(
            [".venv/bin/alembic", "upgrade", "head"], env=env, check=True, capture_output=True
        )
        with engine.connect() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0022"
            assert (
                db.scalar(text("SELECT name FROM contacts WHERE id=:id"), {"id": cid}) == "Original"
            )
            assert (
                db.scalar(text("SELECT phone FROM call_attempts WHERE id=:id"), {"id": attempt})
                == "+79990000101"
            )
            assert db.scalar(text("SELECT count(*) FROM campaigns")) == 1
            assert db.scalar(text("SELECT route FROM campaigns WHERE id=:id"), {"id": camp}) == "megafon_vats"
            assert db.scalar(text("SELECT archived FROM campaigns WHERE id=:id"), {"id": camp}) is True
            assert db.scalar(text("SELECT hidden_from_journal FROM call_attempts WHERE id=:id"), {"id": attempt}) is True
        subprocess.run([".venv/bin/alembic", "check"], env=env, check=True, capture_output=True)
        # A downgrade must not discard an operator's live/pending queue.
        from sqlalchemy.orm import Session

        from ats.models import Operator, User, WidgetDialer

        with Session(engine) as db, db.begin():
            user = User(tenant_id=tid, login="dialer-upgrade", password_hash="fixture", role="operator")
            db.add(user)
            db.flush()
            operator = Operator(tenant_id=tid, user_id=user.id, name="Upgrade operator", extension="700", status="free")
            db.add(operator)
            db.flush()
            batch = WidgetDialer(tenant_id=tid, operator_id=operator.id, amo_user_id=123,
                                 client_request_id=uuid.uuid4(), delay_seconds=30)
            db.add(batch)
            db.flush()
            batch_id = batch.id
        rejected = subprocess.run([".venv/bin/alembic", "downgrade", "0021"], env=env, capture_output=True, text=True)
        assert rejected.returncode != 0 and "Stop browser dialer queues with a delay" in rejected.stderr
        with engine.begin() as db:
            assert db.scalar(text("SELECT delay_seconds FROM widget_dialers WHERE id=:id"), {"id": batch_id}) == 30
            db.execute(text("UPDATE widget_dialers SET delay_seconds=0"))
        subprocess.run([".venv/bin/alembic", "downgrade", "0021"], env=env, check=True, capture_output=True)
        subprocess.run([".venv/bin/alembic", "upgrade", "head"], env=env, check=True, capture_output=True)
        with engine.connect() as db:
            assert db.scalar(text("SELECT delay_seconds FROM widget_dialers WHERE id=:id"), {"id": batch_id}) == 0
            assert db.scalar(text("SELECT count(*) FROM call_attempts WHERE id=:id"), {"id": attempt}) == 1
        rejected = subprocess.run([".venv/bin/alembic", "downgrade", "0019"], env=env, capture_output=True, text=True)
        assert rejected.returncode != 0 and "Stop browser dialer queues" in rejected.stderr
        with engine.begin() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0022"
            db.execute(text("UPDATE widget_dialers SET state='stopped'"))
        subprocess.run([".venv/bin/alembic", "downgrade", "0019"], env=env, check=True, capture_output=True)
        subprocess.run([".venv/bin/alembic", "upgrade", "head"], env=env, check=True, capture_output=True)
        with engine.begin() as db:
            assert db.scalar(text("SELECT channel_units FROM call_attempts WHERE id=:id"), {"id": attempt}) == 1
            db.execute(text("UPDATE call_attempts SET call_flow='mobile_callback',channel_units=2 WHERE id=:id"), {"id": attempt})
        rejected = subprocess.run(
            [".venv/bin/alembic", "downgrade", "0011"], env=env, capture_output=True, text=True,
        )
        assert rejected.returncode != 0 and "Callback history/configuration exists" in rejected.stderr
        with engine.connect() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0022"
            assert db.scalar(text("SELECT channel_units FROM call_attempts WHERE id=:id"), {"id": attempt}) == 2
    finally:
        engine.dispose()
        with admin.connect() as db:
            db.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()
