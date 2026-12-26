"""Loopback-only cold-start and fallback tests with a real Asterisk and local Unix AGI."""

import subprocess
import threading
import time

import pytest
import uvicorn
from callback_smoke import native_asterisk as native_fixture
from cryptography.fernet import Fernet
from sqlalchemy import select
from test_callback_affinity import seed
from test_mobile_callback import callback as callback_fixture

from ats.config import settings
from ats.connections import save_provider_config
from ats.db import session
from ats.models import InboundCall, InboundCallback, Operator, Outbox, now
from ats.return_call_agi import app
from ats.workers import Worker

native_asterisk, callback = native_fixture, callback_fixture


@pytest.fixture
def widget(callback, monkeypatch):
    monkeypatch.setenv("ATS_CONNECTION_ENCRYPTION_KEY", Fernet.generate_key().decode())
    settings.cache_clear()
    return {**callback, "incoming": True}


@pytest.mark.parametrize("native_asterisk", ["browser"], indirect=True)
@pytest.mark.parametrize("path", ["profile_only", "agi_only", "fallback_answer"])
def test_cold_incoming_without_outbound(factory, widget, native_asterisk, tmp_path, monkeypatch, path):
    # No outbound calls. Test the AMI subscription without affinity, and
    # separately an unregistered preferred SIP target with no AMI subscriber.
    monkeypatch.delenv("ATS_AMI_SECRET")
    settings.cache_clear()
    with factory.begin() as db:
        save_provider_config(db, widget["tenant_id"], {"ami": {"secret": "fixture-secret"}})
        if path != "profile_only":
            db.get(Operator, widget["operator_id"]).connection_method = "sip"
            seed(db, widget, "standard", now())

    def sessions():
        with factory() as db:
            yield db

    app.dependency_overrides[session] = sessions
    server = uvicorn.Server(uvicorn.Config(app, uds=str(tmp_path / "native/return-call.sock"),
                                          log_level="error", access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    worker = Worker(factory)
    try:
        until = time.monotonic() + 10
        while not server.started and time.monotonic() < until:
            time.sleep(.02)
        assert server.started
        if path == "profile_only":
            assert not settings().ami_secret.get_secret_value()
            assert worker.maintain_ami().channels() == []
        expected = "failed"
        if path == "fallback_answer":
            expected = "completed"
            dialplan = tmp_path / "native/extensions.conf"
            before, hangup, end = dialplan.read_text().rpartition(" same => n,Hangup()")
            assert hangup and not end.strip()
            dialplan.write_text(before + " same => n,Dial(PJSIP/89990000101@mcm-cli-9990000101,5,gS(2))\n" + hangup + end)
            subprocess.run(["docker", "exec", native_asterisk, "asterisk", "-C", "/input/asterisk.conf",
                            "-rx", "dialplan reload"], check=True, capture_output=True)
        subprocess.run(["docker", "exec", native_asterisk, "python3", "/input/return_peer.py"],
                       timeout=20, check=True)
        until = time.monotonic() + 5
        while time.monotonic() < until:
            with factory() as db:
                call = db.scalars(select(InboundCall)).one_or_none()
                if call and call.status == expected:
                    break
            time.sleep(.05)
        assert call and call.status == expected
        if path == "fallback_answer":
            assert call.duration_seconds > 0
        with factory() as db:
            offer = db.get(InboundCallback, call.id)
            if path != "profile_only":
                assert offer and offer.released_at and not offer.answered_at
                assert db.get(Operator, widget["operator_id"]).status == "free"
            else:
                assert offer is None
            assert db.scalars(select(Outbox).where(
                Outbox.dedupe_key == f"crm-inbound:{call.id}"
            )).one().kind == "crm"
    finally:
        worker.close()
        server.should_exit = True
        thread.join(timeout=5)
        app.dependency_overrides.pop(session, None)
