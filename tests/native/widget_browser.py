"""Opt-in real Chromium -> WSS -> Asterisk -> loopback SIP/RTP bridge.

PYTHONPATH=tests:tests/native pytest tests/native/widget_browser.py
Requires Docker, Chromium and Node Playwright. Only the amoCRM SDK/data are fixtures;
the shipped widget, API, JWT authentication, SQL, workers, SIP and media are real.
"""

import io
import json
import math
import os
import runpy
import subprocess
import threading
import time
import wave
from array import array
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import jwt
import pytest
import uvicorn
from callback_smoke import native_asterisk as asterisk_fixture
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import select
from test_mobile_callback import callback as callback_fixture
from test_widget_protocol import SECRET, create, payload
from test_widget_protocol import widget as widget_fixture

from ats.config import settings
from ats.connections import save_provider_config
from ats.models import (
    Attempt,
    CallerNumber,
    InboundCall,
    Operator,
    Outbox,
    User,
    WidgetCall,
    WidgetDialer,
)
from ats.workers import Worker

native_asterisk, callback, widget_base = asterisk_fixture, callback_fixture, widget_fixture
TURN_IMAGE = "coturn/coturn@sha256:71c3c990283385567f11794ee692e3a47b66fd9b0bb39e42afbe776e331dd888"


@pytest.fixture
def widget(widget_base, factory, request, monkeypatch):
    widget = widget_base
    widget["cross"] = request.param is True
    widget["parallel"] = request.param in {"parallel", "parallel_amd_sessions"}
    widget["disconnect"] = request.param == "disconnect"
    widget["ringback"] = request.param == "ringback"
    widget["bulk"] = request.param in {"bulk", "bulk_delay", "parallel_amd_bulk", "bulk_silent"}
    widget["silent_customer"] = request.param == "bulk_silent"
    widget["delay"] = 4 if request.param == "bulk_delay" else 0
    widget["navigate"] = request.param == "navigate"
    widget["journal"] = request.param == "journal"
    widget["drag"] = request.param == "drag"
    widget["amd"] = request.param in {"parallel_amd", "parallel_amd_sessions", "parallel_amd_bulk"}
    widget["incoming"] = request.param == "incoming"
    widget["stale_turn"] = request.param == "stale_turn"
    widget["recipient_id"] = widget["operator_id"]
    widget["recipient_amo_id"] = 7654321
    if request.param is True:
        with factory.begin() as db:
            user = User(tenant_id=widget["tenant_id"], login="native-recipient", role="operator", password_hash="fixture")
            db.add(user)
            db.flush()
            operator = Operator(tenant_id=widget["tenant_id"], user_id=user.id, name="Native responsible",
                                extension="705", status="free")
            db.add(operator)
            db.flush()
            widget["recipient_id"], widget["recipient_amo_id"] = operator.id, 7654322
            save_provider_config(db, widget["tenant_id"], {"amocrm": {
                "operator_user_map": {"704": 7654321, "705": 7654322},
            }})
        widget["raw_card"]["responsible_user_id"] = 7654322
    if widget["bulk"]:
        from ats import api_widget

        base_crm = api_widget.AmoCRM
        contacts = {123: {**widget["raw_contact"], "name": "Native customer"},
                    124: {**widget["raw_contact"], "id": 124, "name": "Second customer",
                          "custom_fields_values": [{"field_code": "PHONE", "values": [{"value": "+79990001001"}]}]},
                    125: {**widget["raw_contact"], "id": 125, "name": "Different tag customer",
                          "custom_fields_values": [{"field_code": "PHONE", "values": [{"value": "+79990001002"}]}]}}
        leads = {101+i: {"id": 101+i, "name": f"Native deal {i+1}", "responsible_user_id": 7654321,
                        "custom_fields_values": [{"field_id": 501, "values": [{"enum_id": 51, "value": "ндз1"}]}],
                        "pipeline_id": 10, "status_id": 11, "_embedded": {"contacts": [{"id": 123+i, "is_main": True}],
                            "tags": [{"id": 701 if i == 0 else 703 if i == 1 else 702}]}}
                 for i in range(3)}
        status_field = {"id": 501, "name": "СТАТУС", "type": "select", "enums": [{"id": 51, "value": "ндз1"}]}

        class CRM(base_crm):
            def read(self, path, params=None):
                if path == "/api/v4/leads/tags":
                    tags = [{"id": 701, "name": "VICTORY NEW"}, {"id": 702, "name": "Other tag"}, {"id": 703, "name": "КНАМ-ЗВОНКИ"}]
                    selected = {value for key, value in (params or {}).items() if key.startswith("filter[id]")}
                    return {"_embedded": {"tags": [row for row in tags if not selected or row["id"] in selected]}}
                if path == "/api/v4/leads/custom_fields":
                    return {"_embedded": {"custom_fields": [status_field]}}
                if path == "/api/v4/leads/custom_fields/501":
                    return status_field
                if path == "/api/v4/leads/pipelines":
                    return {"_embedded": {"pipelines": [{"id": 10, "name": "Native pipeline",
                            "_embedded": {"statuses": [{"id": 11, "name": "Native stage"}]}}]}}
                if path in ("/api/v4/leads", "/api/v4/contacts"):
                    source = leads if path.endswith("leads") else contacts
                    ids = {int(value) for key, value in (params or {}).items() if key.startswith("filter[id]")}
                    return {"_embedded": {path.rsplit("/", 1)[-1]: [row for key, row in source.items() if not ids or key in ids]}}
                for kind, source in (("leads", leads), ("contacts", contacts)):
                    if path.startswith(f"/api/v4/{kind}/") and not path.endswith("/links"):
                        return source[int(path.rsplit("/", 1)[-1])]
                return super().read(path, params)

        for module in ("api_widget", "widget_bulk", "workers"):
            monkeypatch.setattr(f"ats.{module}.AmoCRM", CRM)
        with factory.begin() as db:
            for number in db.scalars(select(CallerNumber)):
                number.cooldown_seconds = 0
    return widget


@pytest.fixture
def turn_server(native_asterisk, tmp_path):
    # Also proves media through restrictive corporate networks: only client TCP is used.
    name = "atos-native-turn-" + uuid4().hex[:10]
    address = subprocess.check_output(["docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", native_asterisk], text=True).strip()
    render = runpy.run_path(str(Path(__file__).parents[2] / "scripts/install-widget-turn.py"))["turn_config"]
    # In production both services share a VPS; the test uses separate isolated containers.
    config = render(address, "fixture-turn-secret-for-native-only").replace(f"relay-ip={address}\n", "")
    private = tmp_path / "turnserver.conf"
    private.write_text(config)
    private.chmod(0o644)  # Synthetic fixture secret, readable by the image's nobody user.
    subprocess.run(["docker", "run", "-d", "--name", name, "-p", "127.0.0.1::3478/tcp",
                    "--mount", f"type=bind,src={private},dst=/input/turnserver.conf,readonly", TURN_IMAGE,
                    "-c", "/input/turnserver.conf", "--log-file=stdout", "-v"], check=True, capture_output=True)
    try:
        port = int(subprocess.check_output(["docker", "port", name, "3478/tcp"], text=True).strip().rsplit(":", 1)[1])
        yield port
    finally:
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
        Path(".runtime/widget-turn.log").write_text(logs.stdout + logs.stderr)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def certificate(folder):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(datetime.now(UTC) - timedelta(minutes=1))
            .not_valid_after(datetime.now(UTC) + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .sign(key, hashes.SHA256()))
    (folder / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (folder / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))


@pytest.mark.parametrize("native_asterisk", ["browser"], indirect=True)
@pytest.mark.parametrize("widget", [False], indirect=True)
def test_native_unregistered_browser_fails_before_any_originate(factory, widget, native_asterisk, monkeypatch):
    for key, value in {"ATS_WEBRTC_ENABLED": "true", "ATS_WEBRTC_WSS_URL": "wss://ats.example.invalid/ws",
                       "ATS_WEBRTC_SIP_DOMAIN": "localhost"}.items():
        monkeypatch.setenv(key, value)
    settings.cache_clear()
    session_id = str(uuid4())
    for path, extra in [("lease", {}), ("heartbeat", {"registered": True})]:
        response = widget["client"].post("/api/v1/amo/widget/v2/agent/" + path,
            json={"session_id": session_id, **extra}, headers=widget["headers"])
        assert response.status_code == 200, response.text
    call_id = create(widget, payload(mode="browser", protocol_version=3))["call_id"]
    response = widget["client"].post(f"/api/v1/amo/widget/v2/calls/{call_id}/start", headers=widget["headers"])
    assert response.status_code == 202
    worker = Worker(factory)
    worker.schedule()
    worker.telephony()
    with factory() as db:
        call = db.scalar(select(Attempt))
        assert call.status == "failed" and call.reason == "browser_not_registered"
        assert db.get(Operator, widget["operator_id"]).status == "free"
    assert worker.driver("multicom_ami", widget["tenant_id"]).channels() == []
    peer = json.loads(subprocess.check_output(["docker", "exec", native_asterisk, "cat", "/tmp/peer-state.json"], text=True))
    assert peer["invites"] == []


@pytest.mark.parametrize("native_asterisk", ["browser"], indirect=True)
@pytest.mark.parametrize("widget", [False, True, "parallel", "disconnect", "ringback", "bulk", "incoming", "stale_turn", "bulk_delay", "navigate", "parallel_amd", "parallel_amd_sessions", "parallel_amd_bulk", "drag", "bulk_silent", "journal"], indirect=True,
                         ids=["self", "other-responsible", "shared-account", "close-participant", "ringback-to-voice", "sequential-queue", "incoming-return", "expired-turn", "queue-delay", "same-tab-navigation", "parallel-amd", "parallel-amd-sessions", "parallel-amd-bulk", "movable-phone", "queue-silent-carrier", "personal-journal"])
def test_shipped_widget_real_webrtc_bridge_and_hangup(factory, widget, native_asterisk, turn_server, tmp_path, monkeypatch):
    from ats.api import app

    root = Path(__file__).parents[2]
    if widget["bulk"]:
        monkeypatch.setenv("ATS_AMI_RECORD_CALLS", "true")
        # A known microphone tone identifies the operator in the server WAV,
        # independently of the two different customer tones and local ringback.
        with wave.open(str(tmp_path / "microphone.wav"), "wb") as output:
            output.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            output.writeframes(array("h", (int(12000 * math.sin(2 * math.pi * 1700 * i / 48000))
                                          for i in range(48000))).tobytes())
    shadow = widget["bulk"] and widget["amd"]
    if shadow:
        (tmp_path / "amd2").mkdir()
        monkeypatch.setenv("ATS_AMI_AMD2_ENABLED", "true")
        monkeypatch.setenv("ATS_ASTERISK_RECORDINGS_DIR", str(tmp_path))
    if widget["amd"]:
        for key, value in {"ATS_AMI_AMD_ENABLED": "true", "ATS_AMI_AMD_TOTAL_ANALYSIS_MS": "5000",
                           "ATS_AMI_AMD_GREETING_MS": "10000", "ATS_AMI_AMD_MAX_WORD_MS": "10000"}.items():
            monkeypatch.setenv(key, value)
    subprocess.run(["docker", "exec", native_asterisk, "asterisk", "-C", "/input/asterisk.conf", "-rx", "rtp set debug on"], check=True, capture_output=True)
    certificate(tmp_path)
    # Uvicorn binds an ephemeral local port; no external CRM or PSTN is contacted.
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started
    api_port = server.servers[0].sockets[0].getsockname()[1]
    return_server = return_thread = None
    if widget["incoming"]:
        from ats.db import session
        from ats.return_call_agi import app as return_app

        return_app.dependency_overrides[session] = app.dependency_overrides[session]
        return_server = uvicorn.Server(uvicorn.Config(return_app, uds=str(tmp_path / "native/return-call.sock"),
                                                     log_level="error", access_log=False))
        return_thread = threading.Thread(target=return_server.run, daemon=True)
        return_thread.start()
        deadline = time.monotonic() + 10
        while not return_server.started and time.monotonic() < deadline:
            time.sleep(.02)
        assert return_server.started
    ws_port = int(subprocess.check_output(["docker", "port", native_asterisk, "8088/tcp"], text=True).strip().rsplit(":", 1)[1])
    config_path = tmp_path / "fixture.json"
    config_path.write_text(json.dumps({"root": str(root), "apiPort": api_port, "wsPort": ws_port,
                                       "folder": str(tmp_path), "cross": widget["cross"],
                                       "parallel": widget["parallel"], "disconnect": widget["disconnect"],
                                       "ringback": widget["ringback"],
                                       "bulk": widget["bulk"],
                                       "incoming": widget["incoming"],
                                       "staleTurn": widget["stale_turn"],
                                       "delaySeconds": widget["delay"], "navigate": widget["navigate"], "drag": widget["drag"],
                                       "journal": widget["journal"],
                                       "serverRingbackReference": bool(os.environ.get("ATS_NATIVE_CALLBACK_DIALPLAN"))}))
    # The Node process opens a TLS proxy and reports its port before launching Chromium.
    output = (tmp_path / "browser.log").open("w")
    process = subprocess.Popen(["node", str(Path(__file__).with_name("widget_browser.cjs")), str(config_path)], stdout=output, stderr=subprocess.STDOUT)
    worker = Worker(factory)
    try:
        ready = tmp_path / "gateway.json"
        deadline = time.monotonic() + 10
        while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready.exists(), (tmp_path / "browser.log").read_text()
        port = json.loads(ready.read_text())["port"]
        origin = f"https://localhost:{port}"
        for key, value in {"ATS_PUBLIC_ORIGIN": origin, "ATS_WEBRTC_ENABLED": "true",
                           "ATS_WEBRTC_WSS_URL": f"wss://localhost:{port}/asterisk/ws", "ATS_WEBRTC_SIP_DOMAIN": "localhost",
                           "ATS_WEBRTC_TURN_URLS": json.dumps([f"turn:127.0.0.1:{turn_server}?transport=tcp"]),
                           "ATS_WEBRTC_TURN_SECRET": "fixture-turn-secret-for-native-only"}.items():
            monkeypatch.setenv(key, value)
        settings.cache_clear()
        (tmp_path / "token.txt").write_text(jwt.encode({**widget["claims"], "aud": origin}, SECRET, algorithm="HS256"))
        (tmp_path / "recipient-token.txt").write_text(jwt.encode({**widget["claims"], "aud": origin,
            "user_id": widget["recipient_amo_id"]}, SECRET, algorithm="HS256"))
        deadline = time.monotonic() + 75
        return_started, return_poll_at = False, 0
        while process.poll() is None and time.monotonic() < deadline:
            if shadow:
                (tmp_path / "amd2" / f".ready-{widget['tenant_id']}").touch()
            worker.schedule()
            worker.telephony()
            worker.call_control()
            worker.inbox()
            if widget["incoming"] and (tmp_path / "return-ready").exists():
                if not return_started:
                    subprocess.run(["docker", "exec", "-d", native_asterisk, "python3", "/input/return_peer.py"], check=True)
                    return_started = True
                if time.monotonic() >= return_poll_at:
                    result = subprocess.run(["docker", "exec", native_asterisk, "cat", "/tmp/return-peer-state.json"], capture_output=True, text=True)
                    if result.returncode == 0:
                        (tmp_path / "return-progress.json").write_text(result.stdout)
                    return_poll_at = time.monotonic() + .25
            time.sleep(0.05)
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=5)
        logs = (tmp_path / "browser.log").read_text()
        Path(".runtime/widget-browser.log").write_text(logs)
        assert process.returncode == 0, logs
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            worker.call_control()
            worker.inbox()
            with factory() as db:
                rows = db.scalars(select(Attempt)).all()
                if rows and all(row.status in {"completed", "failed"} for row in rows):
                    observations_done = True
                    if widget["amd"]:
                        from ats.models import AnswerDetection

                        observations_done = all(db.get(AnswerDetection, row.id).finished_at for row in rows)
                    if observations_done:
                        break
            time.sleep(0.05)
        with factory() as db:
            attempts = db.scalars(select(Attempt).order_by(Attempt.created_at, Attempt.id)).all()
            assert len(attempts) == (2 if widget["parallel"] or widget["bulk"] else 1)
            assert all(row.status == "completed" for row in attempts), [(row.status, row.reason) for row in attempts]
            if widget["parallel"]:
                assert len({row.route_snapshot["operator_endpoint"] for row in attempts}) == 2
            attempt = attempts[0]
            assert attempt.call_flow == "browser_callback" and attempt.channel_units == 1
            assert attempt.bridged_at and attempt.bridge_ended_at
            if widget["amd"]:
                from ats.models import AnswerDetection

                for checked in attempts:
                    detection = db.get(AnswerDetection, checked.id)
                    assert detection and detection.started_at and detection.finished_at
                    assert detection.parameters["observer"]["mode"] == "parallel"
                    assert checked.bridged_at < detection.finished_at
            assert db.get(Operator, widget["operator_id"]).status == "free"
            assert db.get(Operator, widget["recipient_id"]).status == "free"
            assert attempt.route_snapshot["operator_id"] == str(widget["recipient_id"])
            calls = db.scalars(select(WidgetCall)).all()
            assert all(call.media_ready_at and call.cancel_requested for call in calls)
            call = calls[0]
            assert call.operator_id == widget["recipient_id"]
            assert call.initiator_user_id == db.get(Operator, widget["operator_id"]).user_id
            crm = db.scalar(select(Outbox).where(Outbox.kind == "crm"))
            assert crm.payload["amo_responsible_user_id"] == widget["recipient_amo_id"]
            if widget["bulk"]:
                batch = db.scalar(select(WidgetDialer))
                assert batch.state == "completed"
                assert attempts[0].bridge_ended_at <= attempts[1].created_at
                if widget["delay"]:
                    assert attempts[1].created_at >= attempts[0].ended_at + timedelta(seconds=widget["delay"])
            if widget["incoming"]:
                incoming = db.scalar(select(InboundCall))
                assert incoming.status == "completed" and incoming.duration_seconds > 0
                assert incoming.crm_context["entity_type"] == "leads" and incoming.crm_context["entity_id"] == 101
        peer = json.loads(subprocess.check_output(["docker", "exec", native_asterisk, "cat", "/tmp/peer-state.json"], text=True))
        assert len(peer["invites"]) == (2 if widget["parallel"] or widget["bulk"] else 1)
        assert all(row["role"] == "customer" for row in peer["invites"])
        assert peer["rtp_packets"] > 5
        if widget["bulk"]:
            for index, checked in enumerate(attempts):
                path = f"/var/spool/asterisk/monitor/ats-beta/{checked.id}.wav"
                recording = subprocess.check_output(["docker", "exec", native_asterisk, "cat", path])
                with wave.open(io.BytesIO(recording), "rb") as audio:
                    assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 8000)
                    samples = array("h", audio.readframes(audio.getnframes()))
                assert len(samples) >= 6000
                energy = sum(value * value for value in samples)
                fractions = {}
                for frequency in (425, 500, 1000, 1700):
                    coefficient = 2 * math.cos(2 * math.pi * frequency / 8000)
                    previous = older = 0
                    for value in samples:
                        current = value + coefficient * previous - older
                        older, previous = previous, current
                    power = previous * previous + older * older - coefficient * previous * older
                    fractions[frequency] = 2 * power / (len(samples) * energy)
                print("server recording tone fractions", index, fractions)
                assert fractions[1700] > .01, fractions  # Operator captured on both calls.
                customer, other = (500, 1000) if checked.phone == "+79990000101" else (1000, 500)
                if shadow:
                    for side, expected, excluded in (("rx", customer, 1700), ("tx", 1700, customer)):
                        split = f"/var/spool/asterisk/monitor/ats-beta/amd2/{checked.id}.{side}.wav"
                        clip = subprocess.check_output(["docker", "exec", native_asterisk, "cat", split])
                        with wave.open(io.BytesIO(clip), "rb") as track:
                            signal = array("h", track.readframes(track.getnframes()))
                        for hz in (expected, excluded):
                            coefficient = 2 * math.cos(2 * math.pi * hz / 8000)
                            a = b = 0
                            for sample in signal:
                                a, b = sample + coefficient*a - b, a
                            share = 2*(a*a + b*b - coefficient*a*b) / (len(signal)*sum(x*x for x in signal))
                            print("split track", index, side, hz, share)
                            assert (share > .01 if hz == expected else share < .01)
                silent = checked.phone == "+79990000101" and widget["silent_customer"]
                assert (fractions[customer] < .01 if silent else fractions[customer] > .07), fractions
                assert fractions[other] < .01, fractions  # No audio leaks from the previous call.
                assert fractions[425] < .01, fractions  # Browser ringback never enters the WAV directly.
        if widget["amd"]:
            for _ in range(30):
                remaining = worker.driver("multicom_ami", widget["tenant_id"]).channels()
                if not remaining:
                    break
                time.sleep(.05)
            assert remaining == [], remaining
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        server.should_exit = True
        thread.join(timeout=5)
        output.close()
        if return_server:
            return_server.should_exit = True
            return_thread.join(timeout=5)
            return_app.dependency_overrides.pop(session, None)
