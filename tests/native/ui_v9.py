"""Real browser, built RATS v9 UI, cookies/CSRF, API and PostgreSQL; no SIP calls."""

import json
import os
import subprocess
import threading
import time
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import uvicorn
from fastapi.routing import APIRoute
from test_personal_call_visibility import personal as personal_fixture

from ats.config import settings
from ats.events import hub
from ats.models import Attempt, CallLeg, Campaign, Operator, QueueEntry, now

personal = personal_fixture


def test_v9_both_roles_real_api(factory, client, personal, monkeypatch, tmp_path):
    from ats.api import app

    # Only this loopback test server exposes fixture transitions. They change
    # PostgreSQL rows and emit the same bounded invalidation as live workers.
    live = {}
    with factory.begin() as db:
        for name in ("alice", "bob"):
            own = personal[name]
            previous = db.get(Attempt, own["attempts"][0])
            attempt = Attempt(tenant_id=personal["tenant"], item_id=previous.item_id, ordinal=3,
                route="multicom_ami", status="accepted", phone=own["phone"],
                contact_name=f"Клиент {name}", caller_number="9990000101", call_flow="browser_callback",
                created_at=now()-timedelta(seconds=30),
                route_snapshot={"operator_id": str(own["operator"]), "operator_name": "Одинаковое имя"})
            db.add(attempt)
            db.flush()
            db.add(QueueEntry(tenant_id=personal["tenant"], attempt_id=attempt.id,
                             operator_id=own["operator"], status="accepted"))
            db.add(CallLeg(tenant_id=personal["tenant"], attempt_id=attempt.id,
                           role="customer", phone=own["phone"], status="ringing"))
            db.get(Operator, own["operator"]).status = "busy"
            live[name] = attempt.id

    control_path = f"/__v9_fixture_{uuid4().hex}"

    def transition(phase: str, name: str = "alice"):
        from sqlalchemy import select

        with factory.begin() as db:
            if phase == "pause_campaign":
                db.get(Campaign, personal["campaign"]).status = "paused"
            elif phase in {"answer", "finish"}:
                attempt = db.get(Attempt, live[name])
                leg = db.scalar(select(CallLeg).where(CallLeg.attempt_id == attempt.id))
                if phase == "answer":
                    attempt.status = "answered"
                    attempt.answered_at = attempt.bridged_at = now()
                    leg.status = "answered"
                    leg.dial_status = "ANSWER"
                    leg.answered_at = leg.entered_bridge_at = now()
                else:
                    attempt.status = "completed"
                    attempt.result = "answered"
                    attempt.ended_at = now()
                    leg.status = "ended"
                    leg.ended_at = now()
                    db.scalar(select(QueueEntry).where(QueueEntry.attempt_id == attempt.id)).status = "completed"
                    db.get(Operator, personal[name]["operator"]).status = "free"
            else:
                raise ValueError("Unknown fixture transition")
        hub.publish(personal["tenant"])
        return {"ok": True}

    control_route = APIRoute(control_path, transition, methods=["POST"])
    app.router.routes.insert(0, control_route)
    monkeypatch.setenv("ATS_TELEPHONY_TENANT_ID", str(personal["tenant"]))
    monkeypatch.setenv("ATS_LIVE_CALLS_ENABLED", "false")
    settings.cache_clear()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(.02)
        assert server.started
        port = server.servers[0].sockets[0].getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        monkeypatch.setenv("ATS_PUBLIC_ORIGIN", origin)
        settings.cache_clear()
        fixture = tmp_path / "v9-browser.json"
        fixture.write_text(json.dumps({
            "origin": origin, "root": str(Path(__file__).parents[2]),
            "tenant": str(personal["tenant"]),
            "controlPath": control_path, "live": {key: str(value) for key, value in live.items()},
            "alice": {key: str(value) for key, value in personal["alice"].items() if key != "attempts"},
            "bob": {key: str(value) for key, value in personal["bob"].items() if key != "attempts"},
        }))
        log = Path(".runtime/v9-browser.log")
        with log.open("w") as output:
            result = subprocess.run(["node", str(Path(__file__).with_suffix(".cjs")), str(fixture)],
                                    stdout=output, stderr=subprocess.STDOUT, text=True, timeout=160,
                                    env=os.environ.copy())
        assert result.returncode == 0, log.read_text()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        app.router.routes.remove(control_route)
