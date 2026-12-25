import json
import queue
import socket
import socketserver
import threading
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from ats.adapters import (
    AMI,
    AmoCRM,
    DeliveryUnknown,
    Megafon,
    Rejected,
    Retryable,
    delivery_failure_detail,
)


def config(**changes):
    return SimpleNamespace(
        **{
            "megafon_url": "https://test.megafon.ru",
            "megafon_user": "beta-manager",
            "megafon_api_key": SecretStr("fixture-key"),
            "amo_url": "https://beta.amocrm.ru",
            "amo_access_token": SecretStr("fixture-key"),
            **changes,
        }
    )


def test_megafon_contract():
    users = []

    def handler(request):
        import json

        assert request.url.path == "/crmapi/v1/makecall"
        assert request.headers["x-api-key"] == "fixture-key"
        payload = json.loads(request.content)
        users.append(payload["user"])
        assert payload["phone"] == "79990000101"
        return httpx.Response(200, json={"callid": "ext-1"})

    driver = Megafon(config(), httpx.Client(transport=httpx.MockTransport(handler)))
    assert driver.originate(uuid4(), "+79990000101") == "ext-1"
    assert driver.originate(uuid4(), "+79990000101", user="operator-1") == "ext-1"
    assert users == ["beta-manager", "operator-1"]


@pytest.mark.parametrize(
    "status,exception", [(429, Retryable), (503, DeliveryUnknown), (401, Rejected), (302, Rejected)]
)
def test_remote_write_failure_policy(status, exception):
    driver = Megafon(
        config(), httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(status)))
    )
    with pytest.raises(exception):
        driver.originate(uuid4(), "+79990000101")


def test_missing_callid_is_unknown():
    driver = Megafon(
        config(),
        httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={}))),
    )
    with pytest.raises(DeliveryUnknown):
        driver.originate(uuid4(), "+79990000101")


def test_amo_existing_marker_prevents_second_write():
    aid = uuid4()
    requests = []

    def handler(request):
        requests.append(request.method)
        return httpx.Response(
            200, json={"_embedded": {"notes": [{"params": {"text": f"ATS#{aid} done"}}]}}
        )

    driver = AmoCRM(config(), httpx.Client(transport=httpx.MockTransport(handler)))
    driver.send(aid, 123, "completed")
    assert requests == ["GET"]


def test_amo_creates_contact_note():
    aid = uuid4()
    requests = []

    def handler(request):
        import json

        requests.append(request.method)
        if request.method == "GET":
            return httpx.Response(204)
        assert request.url.path == "/api/v4/contacts/123/notes"
        assert f"ATS#{aid}" in json.loads(request.content)[0]["params"]["text"]
        return httpx.Response(200, json={})

    AmoCRM(config(), httpx.Client(transport=httpx.MockTransport(handler))).send(
        aid, 123, "completed"
    )
    assert requests == ["GET", "POST"]


@pytest.mark.parametrize("entity_type", ["leads", "contacts", "companies"])
def test_amo_task_reconciles_with_the_same_entity_and_responsible(entity_type):
    attempt_id = uuid4()
    tasks = []

    def handler(request):
        assert request.url.path == "/api/v4/tasks"
        if request.method == "GET":
            assert request.url.params["filter[entity_id]"] == "69447281"
            assert request.url.params["filter[entity_type]"] == entity_type
            return httpx.Response(200, json={"_embedded": {"tasks": tasks}})
        task = json.loads(request.content)[0]
        assert task["entity_id"] == 69447281 and task["entity_type"] == entity_type
        assert task["responsible_user_id"] == 7654322
        tasks.append(task)
        return httpx.Response(200, json={})

    crm = AmoCRM(config(), httpx.Client(transport=httpx.MockTransport(handler)))
    crm.create_task(attempt_id, 69447281, responsible=7654322, entity_type=entity_type)
    crm.create_task(attempt_id, 69447281, responsible=7654322, entity_type=entity_type)
    assert len(tasks) == 1


def test_remote_urls_and_ami_injection_rejected():
    with pytest.raises(Rejected):
        Megafon(config(megafon_url="http://127.0.0.1"))
    with pytest.raises(Rejected):
        AmoCRM(config(amo_url="https://evil.invalid"))
    with pytest.raises(Rejected):
        AMI.encode("Originate", [("Channel", "x\r\nAction: Command")], "id")


def test_ami_real_socket_correlates_response_and_user_event():
    aid = str(uuid4())
    event_received = threading.Event()
    frames = []
    actions = []

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.wfile.write(b"Asterisk Call Manager/5.0\r\n\r\n")
            frame = {}
            while line := self.rfile.readline():
                if line == b"\r\n":
                    if not frame:
                        continue
                    actions.append(frame)
                    reply = f"Response: Success\r\nActionID: {frame['ActionID']}\r\n\r\n"
                    if frame["Action"] == "Originate":
                        reply += f"Event: UserEvent\r\nUserEvent: ATSCall\r\nAttemptID: {aid}\r\nState: completed\r\n\r\n"
                        reply += f"Event: OriginateResponse\r\nResponse: Failure\r\nActionID: {aid}\r\n\r\n"
                    self.wfile.write(reply.encode())
                    self.wfile.flush()
                    frame = {}
                elif b":" in line:
                    key, value = line.decode().split(":", 1)
                    frame[key.strip()] = value.strip()

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def callback(frame):
        frames.append(frame)
        if len(frames) == 2:
            event_received.set()

    driver = AMI(
        config(
            ami_host="127.0.0.1",
            ami_port=server.server_address[1],
            ami_tls=False,
            ami_user="fixture",
            ami_caller_id="9990000101",
            ami_secret=SecretStr("fixture-secret"),
        ),
        callback,
    )
    try:
        assert driver.originate(aid, "+79990000101") == aid
        assert event_received.wait(timeout=2)
        assert actions[1]["Channel"] == "Local/+79990000101@ats-beta/n"
        assert frames[0]["AttemptID"] == aid
        assert frames[1]["Event"] == "OriginateResponse"
    finally:
        driver.close()
        server.shutdown()
        server.server_close()


def test_ami_reader_survives_an_event_handler_failure_and_delivers_the_next_response(caplog):
    client, server = socket.socketpair()
    delivered = threading.Event()
    seen = []

    def callback(frame):
        seen.append(frame["Event"])
        if frame["Event"] == "Hangup":
            raise RuntimeError("fixture-private-handler-value")
        delivered.set()

    driver = AMI(config(), callback)
    driver.sock = client
    reader = threading.Thread(target=driver._read, args=(client,), daemon=True)
    reader.start()

    def respond():
        with server.makefile("rb") as stream:
            frame = {}
            while line := stream.readline():
                if line == b"\r\n":
                    server.sendall((
                        "Event: Hangup\r\nSecret: fixture-private-frame-value\r\n\r\n"
                        f"Response: Success\r\nActionID: {frame['ActionID']}\r\n\r\n"
                        "Event: FullyBooted\r\n\r\n"
                    ).encode())
                    return
                key, value = line.decode().split(":", 1)
                frame[key.strip()] = value.strip()

    responder = threading.Thread(target=respond, daemon=True)
    responder.start()
    try:
        assert driver.action("Ping", [])["Response"] == "Success"
        assert delivered.wait(timeout=2)
        assert reader.is_alive() and driver.sock is client
        assert seen == ["Hangup", "FullyBooted"]
        assert "ami_event_handler_failed type=RuntimeError" in caplog.text
        assert "fixture-private" not in caplog.text
    finally:
        driver.close()
        server.close()
        responder.join(timeout=2)
        reader.join(timeout=2)


@pytest.mark.parametrize("phase", ["send", "response_timeout"])
def test_ami_delivery_failure_metadata_is_bounded_and_never_contains_action_values(monkeypatch, phase):
    class BrokenSocket:
        def sendall(self, payload):
            if phase == "send":
                raise BrokenPipeError(32, "fixture-private-network-value")

    driver = AMI(config(), lambda _: None)
    driver.sock = BrokenSocket()
    if phase == "response_timeout":
        monkeypatch.setattr(queue.Queue, "get", lambda *args, **kwargs: (_ for _ in ()).throw(queue.Empty()))
    with pytest.raises(DeliveryUnknown) as caught:
        driver.action("Originate", [("Variable", "token=fixture-private-action-value")])
    detail = delivery_failure_detail(caught.value)
    assert f"ami_action=Originate; phase={phase}" in detail
    assert ("errno=32" in detail) == (phase == "send")
    assert "fixture-private" not in detail and not driver.pending
    assert delivery_failure_detail(DeliveryUnknown(
        "fixture-private-exception-value", operation="fixture-private-operation", phase="fixture-private-phase",
    )) == "provider_delivery_unknown"


def test_megafon_webhook_auth_durability_and_no_secret_storage(
    client, factory, tenants, monkeypatch
):
    from sqlalchemy import select

    from ats.config import settings
    from ats.models import Inbox

    monkeypatch.setenv("ATS_TELEPHONY_TENANT_ID", str(tenants[0]))
    monkeypatch.setenv("ATS_MEGAFON_CRM_TOKEN", "fixture-webhook-token")
    settings.cache_clear()
    path = f"/webhooks/megafon/{tenants[0]}"
    form = {"cmd": "history", "callid": "call-1", "status": "Success", "crm_token": "wrong"}
    assert client.post(path, data=form).status_code == 403
    form["crm_token"] = "fixture-webhook-token"
    assert client.post(path, data=form).status_code == 200
    assert client.post(path, data=form).status_code == 200
    with factory() as db:
        rows = db.scalars(select(Inbox)).all()
        assert len(rows) == 1 and rows[0].event == "completed"
    form.update(cmd="event", type="ACCEPTED")
    assert client.post(path, data=form).json()["result"] == "accepted_without_state_change"
    form.update(cmd="history", callid="call-2", status="Cancelled")
    assert client.post(path, data=form).status_code == 200
    with factory() as db:
        row = db.scalar(select(Inbox).where(Inbox.external_id == "call-2"))
        assert row is not None and row.event == "failed"
    settings.cache_clear()
