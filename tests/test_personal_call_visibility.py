import csv
import io
import wave
import zipfile
from datetime import timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from ats.config import settings
from ats.models import (
    Attempt,
    CallerNumber,
    Campaign,
    CampaignItem,
    Contact,
    HistoricalCall,
    InboundCall,
    InboundCallback,
    Operator,
    QueueEntry,
    Recording,
    User,
    now,
)

PASSWORD = "FixturePasswordOnly.123"


@pytest.fixture
def personal(factory, tenants, password_hash, tmp_path, monkeypatch):
    monkeypatch.setenv("ATS_RECORDINGS_DIR", str(tmp_path))
    settings.cache_clear()
    stamp = now() - timedelta(seconds=5)
    data = {"tenant": tenants[0], "period": {"from": stamp.astimezone(ZoneInfo("Europe/Moscow")).date().isoformat(),
            "to": stamp.astimezone(ZoneInfo("Europe/Moscow")).date().isoformat()}}
    with factory.begin() as db:
        campaign = Campaign(tenant_id=tenants[0], name="Общая кампания", route="multicom_ami", status="running",
                            idempotency_key="personal-fixture", request_hash="fixture")
        db.add(campaign)
        db.add(CallerNumber(tenant_id=tenants[0], phone="9990000101", verified=True))
        db.flush()
        data["campaign"] = campaign.id
        for index, key in enumerate(("alice", "bob")):
            user = User(tenant_id=tenants[0], login=key, role="operator", password_hash=password_hash)
            db.add(user)
            db.flush()
            operator = Operator(tenant_id=tenants[0], user_id=user.id, name="Одинаковое имя", extension=str(711+index))
            contact = Contact(tenant_id=tenants[0], name=f"Клиент {key}", phone=f"+7999555000{index}")
            db.add_all([operator, contact])
            db.flush()
            item = CampaignItem(tenant_id=tenants[0], campaign_id=campaign.id, contact_id=contact.id, status="completed")
            db.add(item)
            db.flush()
            attempts = []
            for ordinal in (1, 2):
                attempt = Attempt(tenant_id=tenants[0], item_id=item.id, ordinal=ordinal, route="multicom_ami",
                    status="completed", result="answered", phone=contact.phone, contact_name=contact.name,
                    caller_number="9990000101", created_at=stamp, answered_at=stamp, ended_at=stamp+timedelta(seconds=30),
                    route_snapshot={"operator_id": str(operator.id), "operator_name": operator.name})
                db.add(attempt)
                db.flush()
                attempts.append(attempt.id)
                if ordinal == 1:
                    db.add(QueueEntry(tenant_id=tenants[0], attempt_id=attempt.id, operator_id=operator.id, status="completed"))
            inbound = InboundCall(tenant_id=tenants[0], external_id=f"incoming-{key}", route="multicom_ami",
                phone=contact.phone, destination="9990000101", status="completed", duration_seconds=20, created_at=stamp)
            db.add(inbound)
            db.flush()
            db.add(InboundCallback(inbound_id=inbound.id, tenant_id=tenants[0], operator_id=operator.id,
                caller_number="9990000101", expires_at=stamp+timedelta(minutes=5), answered_at=stamp, released_at=stamp))
            recording = Recording(tenant_id=tenants[0], attempt_id=attempts[0], storage_key=uuid4().hex,
                content_type="audio/wav", size_bytes=1644)
            db.add(recording)
            db.flush()
            folder = tmp_path / str(tenants[0])
            folder.mkdir(exist_ok=True)
            with wave.open(str(folder / recording.storage_key), "wb") as audio:
                audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                audio.writeframes(bytes(1600))
            data[key] = {"user": user.id, "operator": operator.id, "attempts": attempts,
                         "incoming": inbound.id, "recording": recording.id, "phone": contact.phone}
        db.add(User(tenant_id=tenants[0], login="unmapped", role="operator", password_hash=password_hash))
        db.add(HistoricalCall(tenant_id=tenants[0], route="legacy", source_id="personal-fixture", legacy_id=1,
                             phone="+79995550999", contact_name="Старая запись без владельца", status="completed", created_at=stamp))
    return data


def login(client, data, name):
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    response = client.post("/api/v1/auth/login", json={"tenant_id": str(data["tenant"]), "login": name, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = client.cookies["ats_csrf"]


@pytest.mark.parametrize("name", ["alice", "bob"])
def test_operator_journal_exports_and_totals_are_private(client, personal, name):
    login(client, personal, name)
    own = personal[name]
    expected = {str(value) for value in [*own["attempts"], own["incoming"]]}
    for path in ("/api/v2/calls", "/api/v2/export/calls.csv"):
        response = client.get(path, params=personal["period"])
        assert response.status_code == 200, response.text
        rows = response.json()["calls"] if path.endswith("/calls") else list(csv.DictReader(io.StringIO(response.text.lstrip("\ufeff")), delimiter=";"))
        assert {row["id"] for row in rows} == expected
    report = client.get("/api/v2/analytics", params=personal["period"]).json()
    assert report["summary"]["total"] == 3
    assert {str(row["id"]) for row in report["by_employee"]} == {str(own["operator"])}
    dashboard = client.get("/api/v2/dashboard").json()
    assert dashboard["scope"] == "personal" and dashboard["calls_today"] == 3
    assert {row["id"] for row in dashboard["operators"]} == {str(own["operator"])}
    assert client.get("/api/v1/workspace/reports").json()["total"] == 2
    assert {row["id"] for row in client.get("/api/v1/attempts").json()} == {str(x) for x in own["attempts"]}
    number = client.get("/api/v2/numbers").json()["numbers"][0]
    assert number["dialed_total"] == 2 and number["answered_total"] == 2
    other = personal["bob" if name == "alice" else "alice"]
    spreadsheet = client.get("/api/v2/export/calls.xlsx", params=personal["period"])
    assert spreadsheet.status_code == 200
    with zipfile.ZipFile(io.BytesIO(spreadsheet.content)) as archive:
        cells = archive.read("xl/worksheets/sheet1.xml").decode()
    assert all(ident in cells for ident in expected)
    assert all(str(ident) not in cells for ident in [*other["attempts"], other["incoming"]])


def test_foreign_filters_and_ids_do_not_expand_personal_visibility(client, personal):
    login(client, personal, "alice")
    other = personal["bob"]
    for path in ("/api/v2/calls", "/api/v2/analytics", "/api/v2/export/calls.csv"):
        response = client.get(path, params={**personal["period"], "operator_id": str(other["operator"])})
        assert response.status_code == 200
        if path.endswith("/calls"):
            assert response.json()["total"] == 0
        elif path.endswith("/analytics"):
            assert response.json()["summary"]["total"] == 0
        else:
            assert list(csv.DictReader(io.StringIO(response.text.lstrip("\ufeff")), delimiter=";")) == []
    for ident in [*other["attempts"], other["incoming"]]:
        assert client.get(f"/api/v2/calls/{ident}/timeline").status_code == 404
    for ident in other["attempts"]:
        assert client.get(f"/api/v1/workspace/calls/{ident}").status_code == 404
        assert client.get(f"/api/v2/calls/{ident}/recording").status_code == 404
    for base in ("/api/v2", "/api/v1/workspace"):
        assert client.get(f"{base}/recordings/{other['recording']}").status_code == 404
        assert client.get(f"{base}/recordings/{personal['alice']['recording']}").status_code == 200
    detail = client.get(f"/api/v2/campaigns/{personal['campaign']}").json()
    assert {row["contact_phone"] for row in detail["items"]} == {personal["alice"]["phone"]}
    detail = client.get(f"/api/v1/workspace/campaigns/{personal['campaign']}").json()
    assert {row["phone"] for row in detail["items"]} == {personal["alice"]["phone"]}
    for base in ("/api/v2", "/api/v1/workspace"):
        assert {row["id"] for row in client.get(base+"/operators").json()["operators"]} == {str(personal["alice"]["operator"])}


def test_unmapped_operator_gets_empty_personal_data(client, personal):
    login(client, personal, "unmapped")
    assert client.get("/api/v2/calls").json()["total"] == 0
    assert client.get("/api/v2/analytics", params=personal["period"]).json()["summary"]["total"] == 0
    assert client.get("/api/v2/call-filter-options").json()["operators"] == []
    assert client.get(f"/api/v2/recordings/{personal['alice']['recording']}").status_code == 404


def test_admin_keeps_the_complete_organization_journal(client, personal):
    login(client, personal, "admin")
    result = client.get("/api/v2/calls", params=personal["period"])
    assert result.status_code == 200, result.text
    assert result.json()["total"] == 7
    assert client.get("/api/v2/analytics", params=personal["period"]).json()["summary"]["total"] == 7
    assert len(client.get("/api/v2/call-filter-options").json()["operators"]) == 2
    assert client.get(f"/api/v2/recordings/{personal['bob']['recording']}").status_code == 200
