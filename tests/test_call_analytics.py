import csv
import io
import os
import time
import wave
import zipfile
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from xml.etree import ElementTree

import pytest

from ats.config import settings
from ats.media import attach_recordings
from ats.models import (
    Attempt,
    CallerNumber,
    CallLeg,
    Campaign,
    CampaignItem,
    Contact,
    InboundCall,
    InboundCallback,
    Operator,
    QueueEntry,
    Recording,
    User,
    WidgetCall,
)

BASE = "/api/v2"
WHEN = datetime(2026, 12, 1, 10, tzinfo=UTC)
PERIOD = {"from": "2026-12-01", "to": "2026-12-01"}
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


@pytest.fixture
def history(factory, tenants):
    with factory.begin() as db:
        tenant = tenants[0]
        user = User(
            tenant_id=tenant, login="analytics-manager", role="operator", password_hash="fixture"
        )
        db.add(user)
        db.flush()
        operator = Operator(
            tenant_id=tenant, user_id=user.id, name="Первый менеджер", extension="711"
        )
        db.add(operator)
        numbers = [
            CallerNumber(
                tenant_id=tenant,
                phone=f"+7999000100{i}",
                label=f"Пул {i}",
                provider="multicom_ami",
                verified=True,
            )
            for i in range(1, 5)
        ]
        db.add_all(numbers)
        contact = Contact(
            tenant_id=tenant, name="Один клиент для всех номеров", phone="+79995559900"
        )
        campaign = Campaign(
            tenant_id=tenant,
            name="Общая кампания",
            route="multicom_ami",
            status="completed",
            idempotency_key="fixture",
            request_hash="fixture",
        )
        db.add_all([contact, campaign])
        db.flush()
        item = CampaignItem(tenant_id=tenant, campaign_id=campaign.id, contact_id=contact.id)
        db.add(item)
        db.flush()
        ids = []

        def attempt(pool, answered=False, bridged=False, dialed=True, unknown=False):
            call = Attempt(
                tenant_id=tenant,
                item_id=item.id,
                ordinal=len(ids) + 1,
                route="multicom_ami",
                call_flow="browser_callback",
                status="unknown" if unknown else "completed" if bridged else "failed",
                caller_number=numbers[pool].phone[2:],
                phone=contact.phone,
                contact_name=contact.name,
                created_at=WHEN,
                updated_at=WHEN,
                ended_at=None if unknown else WHEN + timedelta(seconds=80),
                bridged_at=WHEN + timedelta(seconds=20) if bridged else None,
                answered_at=WHEN + timedelta(seconds=20) if bridged else None,
                bridge_ended_at=WHEN + timedelta(seconds=60) if bridged else None,
            )
            db.add(call)
            db.flush()
            ids.append(str(call.id))
            db.add(
                QueueEntry(
                    tenant_id=tenant,
                    attempt_id=call.id,
                    operator_id=operator.id,
                    status="completed",
                )
            )
            db.add(
                CallLeg(
                    tenant_id=tenant,
                    attempt_id=call.id,
                    role="operator",
                    phone="+79990000999",
                    status="answered",
                    answered_at=WHEN,
                )
            )
            if dialed:
                db.add(
                    CallLeg(
                        tenant_id=tenant,
                        attempt_id=call.id,
                        role="customer",
                        phone=contact.phone,
                        status="answered" if answered else "ringing",
                        answered_at=WHEN if answered else None,
                    )
                )
            return call

        attempt(0, True, True)
        attempt(0, True)
        attempt(0)
        attempt(0, dialed=False)
        attempt(0, unknown=True)
        attempt(1, True, True)
        attempt(1, True, True)
        attempt(1)
        attempt(2, True, True)
        incoming = []
        for answered in [True, False]:
            call = InboundCall(
                tenant_id=tenant,
                external_id=str(uuid4()),
                route="multicom_ami",
                phone=contact.phone,
                destination="89990001001",
                contact_id=contact.id,
                status="completed" if answered else "failed",
                created_at=WHEN,
                updated_at=WHEN,
                duration_seconds=30 if answered else 0,
            )
            db.add(call)
            db.flush()
            incoming.append(str(call.id))
            db.add(
                InboundCallback(
                    tenant_id=tenant,
                    inbound_id=call.id,
                    operator_id=operator.id,
                    caller_number="",
                    expires_at=WHEN,
                    released_at=WHEN,
                    answered_at=WHEN if answered else None,
                )
            )
        db.add(CallerNumber(tenant_id=tenants[1], phone=numbers[0].phone, label="Чужой пул"))
        return {
            "ids": ids,
            "incoming": incoming,
            "operator": str(operator.id),
            "campaign": str(campaign.id),
            "item": item.id,
            "tenant": tenant,
            "other_tenant": tenants[1],
            "numbers": [number.phone for number in numbers],
        }


def csv_rows(response):
    assert response.status_code == 200, response.text
    return list(csv.DictReader(io.StringIO(response.text.lstrip("\ufeff")), delimiter=";"))


def test_number_report_only_groups_pool_numbers_and_uses_customer_leg_answers(logged, history):
    response = logged.get(BASE + "/analytics", params={**PERIOD, "min_attempts": 2})
    assert response.status_code == 200, response.text
    report = response.json()
    rows = {row["number"]: row for row in report["by_number"]}
    assert set(rows) == set(history["numbers"])
    assert "+79995559900" not in rows
    a, b, c, d = [rows[number] for number in history["numbers"]]
    assert (
        a["outgoing_attempts"] == 4 and a["network_answers"] == 2 and a["operator_connections"] == 1
    )
    assert a["answer_rate"] == 50 and a["connection_rate"] == 25
    assert a["unknown_outcomes"] == 1 and a["no_answers"] == 1
    assert a["incoming"] == 2 and a["missed"] == 1
    assert b["outgoing_attempts"] == 3 and b["answer_rate"] == 66.7
    assert c["answer_rate"] == 100 and not c["eligible_for_best"]
    assert d["calls"] == 0 and d["outgoing_attempts"] == 0
    assert report["best_number"]["number"] == history["numbers"][1]
    assert report["pool_summary"]["outgoing_attempts"] == 8
    assert report["pool_summary"]["network_answers"] == 5
    assert report["pool_summary"]["answer_rate"] == 62.5
    assert report["by_employee"][0]["incoming_successful"] == 1
    assert "unique_incoming" not in a
    assert logged.get(BASE + "/analytics", params=PERIOD).json()["best_number"] is None
    assert (
        logged.get(BASE + "/analytics", params={**PERIOD, "min_attempts": 1}).json()["best_number"][
            "number"
        ]
        == history["numbers"][2]
    )


@pytest.mark.parametrize(
    "filters",
    [
        {"direction": "out", "result": "reached"},
        {"direction": "in", "operator_id": "operator"},
        {"direction": "missed"},
        {"pool_number": "8 (999) 000-10-01", "result": "not_reached"},
        {"number": "+7 (999) 555-99-00", "result": "unknown"},
        {"q": "Один клиент", "status": "completed"},
        {"only_campaigns": True, "campaign_id": "campaign"},
    ],
)
def test_journal_get_post_csv_and_excel_have_identical_filters(logged, history, filters):
    filters = {
        key: history.get(value, value) if isinstance(value, str) else value
        for key, value in filters.items()
    }
    filters = {**PERIOD, **filters}
    post = logged.post(BASE + "/calls", json=filters)
    get = logged.get(BASE + "/calls", params=filters)
    assert post.status_code == get.status_code == 200, (post.text, get.text)
    ids = {row["id"] for row in post.json()["calls"]}
    assert ids and ids == {row["id"] for row in get.json()["calls"]}
    assert ids == {
        row["id"] for row in csv_rows(logged.get(BASE + "/export/calls.csv", params=filters))
    }
    response = logged.get(BASE + "/export/calls.xlsx", params=filters)
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
        rows = sheet.findall("s:sheetData/s:row", NS)
        excel_ids = {row.find("s:c/s:is/s:t", NS).text for row in rows[1:]}
        assert excel_ids == ids
        assert sheet.find("s:autoFilter", NS).get("ref") == f"A1:U{len(ids) + 1}"


def test_operator_answer_alone_never_counts_as_customer_answer(logged, history):
    rows = logged.post(
        BASE + "/calls", json={**PERIOD, "direction": "out", "result": "reached"}
    ).json()["calls"]
    assert len(rows) == 5
    assert history["ids"][3] not in {row["id"] for row in rows}
    assert history["ids"][1] in {
        row["id"] for row in rows
    }  # Network answered; no conversation bridge.
    missed = logged.post(BASE + "/calls", json={**PERIOD, "direction": "missed"}).json()["calls"]
    assert [row["id"] for row in missed] == [history["incoming"][1]]


def test_pool_filter_and_exports_never_include_client_number_or_foreign_pool(logged, history):
    report = logged.get(
        BASE + "/analytics",
        params={**PERIOD, "pool_number": history["numbers"][1], "min_attempts": 1},
    ).json()
    assert [row["number"] for row in report["by_number"]] == [history["numbers"][1]]
    assert report["summary"]["total"] == 3
    options = logged.get(BASE + "/call-filter-options").json()
    assert len(options["numbers"]) == 4
    assert all(row["label"] != "Чужой пул" for row in options["numbers"])
    for extension in ["csv", "xlsx"]:
        response = logged.get(BASE + f"/export/analytics.{extension}", params=PERIOD)
        assert response.status_code == 200, response.text
        if extension == "csv":
            assert "+79995559900" not in response.text
        else:
            with zipfile.ZipFile(io.BytesIO(response.content)) as z:
                xml = z.read("xl/worksheets/sheet4.xml").decode()
                assert "+79995559900" not in xml and "outgoing_attempts" in xml


def test_export_reads_beyond_page_limit_without_truncating_the_filter(logged, history, factory):
    with factory.begin() as db:
        db.add_all(
            [
                Attempt(
                    tenant_id=history["tenant"],
                    item_id=history["item"],
                    ordinal=1000 + i,
                    route="multicom_ami",
                    status="prepared",
                    phone="+79995559900",
                    contact_name="Bulk",
                    caller_number="9990001001",
                    created_at=WHEN,
                )
                for i in range(601)
            ]
        )
    filters = {**PERIOD, "q": "Bulk", "limit": 1}
    page = logged.get(BASE + "/calls", params=filters).json()
    assert len(page["calls"]) == 1 and page["total"] == 601
    assert len(csv_rows(logged.get(BASE + "/export/calls.csv", params=filters))) == 601


def test_date_filters_use_tenant_timezone_and_validation(logged, history, factory):
    with factory.begin() as db:
        call = db.get(Attempt, UUID(history["ids"][0]))
        call.created_at = datetime(2026, 11, 30, 22, tzinfo=UTC)  # 01:00 on Dec 1 in Moscow.
    assert history["ids"][0] in {
        row["id"] for row in logged.get(BASE + "/calls", params=PERIOD).json()["calls"]
    }
    for path in ["/calls", "/export/calls.csv", "/export/calls.xlsx"]:
        assert (
            logged.get(BASE + path, params={"from": "2026-12-02", "to": "2026-12-01"}).status_code
            == 400
        )
    assert logged.get(BASE + "/analytics", params={"min_attempts": 0}).status_code == 422


def test_dial_status_answer_is_network_evidence_even_without_the_earlier_event(
    logged, history, factory
):
    from sqlalchemy import select

    with factory.begin() as db:
        leg = db.scalar(
            select(CallLeg).where(
                CallLeg.attempt_id == UUID(history["ids"][2]), CallLeg.role == "customer"
            )
        )
        leg.dial_status = "ANSWER"
    report = logged.get(BASE + "/analytics", params={**PERIOD, "min_attempts": 2}).json()
    row = next(item for item in report["by_number"] if item["number"] == history["numbers"][0])
    assert row["network_answers"] == 3 and row["operator_connections"] == 1
    assert row["answer_rate"] == 75


def test_recording_is_listed_playable_seekable_downloadable_and_tenant_scoped(
    logged, history, factory, monkeypatch, tmp_path
):
    monkeypatch.setenv("ATS_RECORDINGS_DIR", str(tmp_path))
    settings.cache_clear()
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * 8000)
    content = output.getvalue()
    directory = tmp_path / str(history["tenant"])
    directory.mkdir()
    (directory / "fixture-recording").write_bytes(content)
    with factory.begin() as db:
        recording = Recording(
            tenant_id=history["tenant"],
            attempt_id=UUID(history["ids"][0]),
            storage_key="fixture-recording",
            content_type="audio/wav",
            size_bytes=len(content),
        )
        db.add(recording)
        db.flush()
        ident = str(recording.id)
    filters = {**PERIOD, "recording_state": "available"}
    result = logged.get(BASE + "/calls", params=filters).json()
    assert result["total"] == 1 and result["calls"][0]["recording"] == f"{BASE}/recordings/{ident}"
    assert len(csv_rows(logged.get(BASE + "/export/calls.csv", params=filters))) == 1
    url = result["calls"][0]["recording"]
    audio = logged.get(url)
    assert audio.status_code == 200 and audio.content == content
    partial = logged.get(url, headers={"Range": "bytes=0-11"})
    assert partial.status_code == 206 and partial.content == content[:12]
    download = logged.get(url, params={"download": "true"})
    assert (
        "attachment" in download.headers["content-disposition"]
        and ".wav" in download.headers["content-disposition"]
    )
    assert (
        logged.get(BASE + f"/calls/{history['ids'][0]}/timeline").json()["recordings"][0]["url"]
        == url
    )
    response = logged.post(
        "/api/v1/auth/login",
        json={
            "tenant_id": str(history["other_tenant"]),
            "login": "admin",
            "password": "FixturePasswordOnly.123",
        },
    )
    assert response.status_code == 200
    assert logged.get(url).status_code == 404
    logged.cookies.clear()
    assert logged.get(url).status_code == 401


def test_automatic_recording_attachment_streams_files_larger_than_the_old_limit(
    history, factory, monkeypatch, tmp_path
):
    source = tmp_path / "asterisk"
    source.mkdir()
    destination = tmp_path / "recordings"
    for key, value in {
        "ATS_CALLBACK_ENABLED": "true",
        "ATS_TELEPHONY_TENANT_ID": str(history["tenant"]),
        "ATS_ASTERISK_RECORDINGS_DIR": str(source),
        "ATS_RECORDINGS_DIR": str(destination),
        "ATS_RECORDING_MAX_FILE_MB": "64",
    }.items():
        monkeypatch.setenv(key, value)
    settings.cache_clear()
    file = source / f"{history['ids'][0]}.wav"
    with file.open("wb") as stream:
        stream.write(b"RIFF\x00\x00\x00\x00WAVE")
        stream.truncate(11 * 1024 * 1024)
    os.utime(file, (time.time() - 30, time.time() - 30))
    attach_recordings(factory)
    from sqlalchemy import select

    with factory() as db:
        recording = db.scalar(
            select(Recording).where(Recording.attempt_id == UUID(history["ids"][0]))
        )
        assert recording is not None and recording.size_bytes == 11 * 1024 * 1024
        assert (
            destination / str(history["tenant"]) / recording.storage_key
        ).stat().st_size == recording.size_bytes


def test_multiple_recordings_choose_latest_without_multiplying_calls_or_answer_rates(
    logged, history, factory
):
    with factory.begin() as db:
        older = Recording(
            tenant_id=history["tenant"], attempt_id=UUID(history["ids"][0]),
            storage_key="older", content_type="audio/wav", size_bytes=16000,
            created_at=WHEN,
        )
        newer = Recording(
            tenant_id=history["tenant"], attempt_id=UUID(history["ids"][0]),
            storage_key="newer", content_type="audio/wav", size_bytes=16000,
            created_at=WHEN + timedelta(seconds=1),
        )
        db.add_all([older, newer])
        db.flush()
        latest_id = newer.id
    result = logged.get(BASE + "/calls", params={**PERIOD, "recording_state": "available"}).json()
    assert result["total"] == 1
    assert result["calls"][0]["recording"] == f"{BASE}/recordings/{latest_id}"
    report = logged.get(BASE + "/analytics", params={**PERIOD, "min_attempts": 2}).json()
    assert report["summary"]["total"] == 11
    assert report["pool_summary"]["network_answers"] == 5
    assert report["pool_summary"]["answer_rate"] == 62.5


def test_employee_report_combines_crm_and_local_names_for_one_identity(logged, history, factory):
    with factory.begin() as db:
        operator = db.get(Operator, UUID(history['operator']))
        operator.name = 'Rinat'
    baseline = logged.get(BASE+'/analytics', params=PERIOD).json()
    expected = baseline['by_employee'][0]
    with factory.begin() as db:
        db.add(WidgetCall(tenant_id=history['tenant'], operator_id=UUID(history['operator']),
            campaign_id=UUID(history['campaign']), client_request_id=uuid4(), request_hash='fixture',
            mode='browser', operator_token='synthetic-token', expires_at=WHEN+timedelta(days=1),
            crm_context={'responsible_name': 'Ринат'}))
    report = logged.get(BASE+'/analytics', params=PERIOD).json()
    assert len(report['by_employee']) == 1
    employee = report['by_employee'][0]
    assert employee['id'] == history['operator'] and employee['name'] == 'Ринат'
    for key in ('calls', 'total_successful', 'incoming_successful', 'outgoing_successful',
                'duration_seconds', 'average_duration_seconds', 'calls_per_day', 'calls_per_hour', 'load_percent'):
        assert employee[key] == expected[key]
    assert report['employee_average'] == baseline['employee_average']
    assert report['summary'] == baseline['summary']
    for suffix in ('csv', 'xlsx'):
        response = logged.get(BASE+f'/export/analytics.{suffix}', params=PERIOD)
        assert response.status_code == 200
        if suffix == 'csv':
            assert 'Ринат' in response.text and 'Rinat' not in response.text
        else:
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                contents = ''.join(archive.read(name).decode() for name in archive.namelist() if name.endswith('.xml'))
                assert 'Ринат' in contents and 'Rinat' not in contents


def test_employee_report_does_not_merge_different_ids_with_the_same_name(logged, history, factory):
    with factory.begin() as db:
        original = db.get(Operator, UUID(history['operator']))
        original.name = 'Ринат'
        user = User(tenant_id=history['tenant'], login='different-rinat', role='operator', password_hash='fixture')
        db.add(user)
        db.flush()
        other = Operator(tenant_id=history['tenant'], user_id=user.id, name='Ринат', extension='712')
        db.add(other)
        db.flush()
        queue = db.query(QueueEntry).filter(QueueEntry.attempt_id == UUID(history['ids'][0])).one()
        queue.operator_id = other.id
        other_id = str(other.id)
    report = logged.get(BASE+'/analytics', params=PERIOD).json()
    assert {row['id'] for row in report['by_employee']} == {history['operator'], other_id}
    assert {row['name'] for row in report['by_employee']} == {'Ринат'}
    assert sum(row['calls'] for row in report['by_employee']) == 11


def test_employee_report_retains_an_operator_with_only_a_latin_name(logged, history, factory):
    with factory.begin() as db:
        db.get(Operator, UUID(history['operator'])).name = 'Rinat'
    report = logged.get(BASE+'/analytics', params=PERIOD).json()
    assert len(report['by_employee']) == 1
    assert report['by_employee'][0]['name'] == 'Rinat' and report['by_employee'][0]['calls'] == 11
