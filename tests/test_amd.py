import csv
import importlib.util
import io
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from test_call_analytics import PERIOD, WHEN
from test_call_analytics import history as history_fixture
from test_mobile_callback import CHANNELS, confirmed, leg_event, native, result, start
from test_mobile_callback import callback as callback_fixture

from ats.config import settings
from ats.connections import settings_for_tenant
from ats.models import AnswerDetection, Attempt, CallerNumber, CallEvent, Operator, Outbox

callback, history = callback_fixture, history_fixture


@pytest.fixture
def amd_call(callback, monkeypatch):
    monkeypatch.setenv("ATS_AMI_AMD_ENABLED", "true")
    settings.cache_clear()
    return callback


def emit(worker, ident, phase="result", status="MACHINE", cause="LONGGREETING-1500-1500", **extra):
    worker.ami_event({"Event": "UserEvent", "UserEvent": "ATSAMD", "AttemptID": ident,
                      "Leg": "customer", "Phase": phase, "AMDStatus": status, "AMDCause": cause,
                      "Channel": CHANNELS["customer"], "Uniqueid": "fixture.customer", **extra})


def emit_parallel(worker, ident, **extra):
    values = {"ObservationMode": "parallel", "ObservedChannel": CHANNELS["customer"],
              "ObservedUniqueid": "fixture.customer", "Uniqueid": "fixture.observer",
              "Channel": f"Local/{ident}@ats-beta-amd-spy-00000001;1", **extra}
    emit(worker, ident, **values)


def answered(factory, data, parallel=False):
    worker, ident = start(factory, data)
    leg_event(worker, ident, "operator", "created")
    leg_event(worker, ident, "operator", "answered")
    confirmed(worker, ident)
    worker.call_control()
    leg_event(worker, ident, "customer", "created")
    leg_event(worker, ident, "customer", "answered")
    (emit_parallel if parallel else emit)(worker, ident, phase="started", status="", cause="")
    return worker, ident


@pytest.mark.parametrize("status", ["HUMAN", "MACHINE", "NOTSURE", "HANGUP", "UNAVAILABLE"])
def test_parallel_results_leave_the_conversation_and_original_result_unchanged(factory, amd_call, status):
    worker, ident = answered(factory, amd_call, parallel=True)
    emit_parallel(worker, ident, status=status)
    with factory() as db:
        detection = db.get(AnswerDetection, UUID(ident))
        assert detection.status == status and detection.finished_at
        assert detection.channel == CHANNELS["customer"]
        assert detection.parameters["observer"]["channel"].endswith(";1")
        assert db.get(Operator, amd_call["operator_id"]).status == "busy"
        assert db.get(Attempt, UUID(ident)).status == "accepted"
        assert not db.scalar(select(Outbox.id).where(Outbox.kind == "control", Outbox.payload["command"].as_string() == "hangup"))
        from ats.amd import frozen_config
        frozen = frozen_config(settings(), detection)
        assert frozen.ami_amd_total_analysis_ms == 5000 and not hasattr(frozen, "observer")
    for role in ("operator", "customer"):
        native(worker, role, "BridgeEnter")
    result(worker, ident)
    for role in ("operator", "customer"):
        native(worker, role, "BridgeLeave")
        native(worker, role, "Hangup")
    with factory() as db:
        assert db.get(Attempt, UUID(ident)).status == "completed"
        assert db.get(Operator, amd_call["operator_id"]).status == "free"


def test_parallel_source_and_customer_identity_cannot_switch_after_start(factory, amd_call):
    worker, ident = answered(factory, amd_call, parallel=True)
    for extra in ({"ObservedChannel": CHANNELS["operator"]}, {"ObservedUniqueid": "wrong"},
                  {"Uniqueid": "wrong.observer"}, {"Channel": f"Local/{uuid4()}@ats-beta-amd-spy-00000001;1"},
                  {"Channel": f"Local/{ident}@ats-beta-amd-spy-00000001;2"}, {"Leg": "operator"},
                  {"ObservationMode": "unknown"}):
        emit_parallel(worker, ident, **extra)
    emit(worker, ident)
    with factory() as db:
        assert db.get(AnswerDetection, UUID(ident)).status == "checking"
    emit_parallel(worker, ident)
    emit_parallel(worker, ident, status="HUMAN")
    with factory() as db:
        assert db.get(AnswerDetection, UUID(ident)).status == "MACHINE"
        assert db.scalar(select(func.count()).select_from(CallEvent).where(CallEvent.attempt_id == UUID(ident), CallEvent.event == "amd_result")) == 1


def test_parallel_result_cannot_replace_a_started_legacy_check(factory, amd_call):
    worker, ident = answered(factory, amd_call)
    emit_parallel(worker, ident)
    with factory() as db:
        assert db.get(AnswerDetection, UUID(ident)).status == "checking"


@pytest.mark.parametrize("event", ["failed", "channel_hangup"])
def test_parallel_hangup_never_rewrites_a_standard_call_terminal_reason(factory, amd_call, event):
    from ats.services import ingest

    worker, ident = answered(factory, amd_call, parallel=True)
    emit_parallel(worker, ident, status="HANGUP", cause="CHANNEL_HANGUP")
    with factory.begin() as db:
        attempt = db.get(Attempt, UUID(ident))
        attempt.call_flow = "standard"
        ingest(db, attempt.tenant_id, "multicom_ami", f"parallel-{event}", ident, event)
    worker.inbox()
    with factory() as db:
        assert db.get(Attempt, UUID(ident)).reason != "customer_ended_during_amd"


@pytest.mark.parametrize("status,kind", [("MACHINE", "robot"), ("HUMAN", "human"),
    ("NOTSURE", "unknown"), ("HANGUP", "unknown"), ("UNAVAILABLE", "unknown")])
def test_amd_observation_does_not_finish_calls_or_release_operator(factory, amd_call, logged, status, kind):
    worker, ident = answered(factory, amd_call)
    emit(worker, ident, status=status)
    with factory() as db:
        detection = db.get(AnswerDetection, UUID(ident))
        assert detection.status == status and detection.finished_at and detection.started_at
        assert db.get(Attempt, UUID(ident)).status == "accepted"
        assert db.get(Operator, amd_call["operator_id"]).status == "busy"
        assert not db.scalar(select(Outbox.id).where(Outbox.kind == "control", Outbox.payload["command"].as_string() == "hangup"))
    call = logged.get("/api/v2/calls").json()["calls"][0]
    assert call["answer_type"] == kind and call["network_answered"] is True
    timeline = logged.get(f"/api/v2/calls/{ident}/timeline").json()
    assert timeline["call"]["amd_status"] == status
    assert [event["event_type"] for event in timeline["events"]].count("amd_result") == 1
    frame = amd_call["provider"].originates[-1]
    assert "__ATS_AMD_ENABLED=1" in frame["Variable"]
    assert "__ATS_AMD_TOTAL_ANALYSIS_MS=5000" in frame["Variable"]
    assert all("," not in variable for variable in frame["Variable"] if "ATS_AMD_" in variable)


def test_amd_cannot_classify_an_operator_or_different_channel_and_is_idempotent(factory, amd_call):
    worker, ident = answered(factory, amd_call)
    for extra in ({"Leg": "operator"}, {"Channel": CHANNELS["operator"]}, {"Uniqueid": "different"}, {"AttemptID": str(uuid4())}):
        emit(worker, ident, **extra)
    with factory() as db:
        assert db.get(AnswerDetection, UUID(ident)).status == "checking"
    emit(worker, ident)
    emit(worker, ident)
    emit(worker, ident, status="HUMAN", cause="HUMAN-800-800")
    with factory() as db:
        assert db.get(AnswerDetection, UUID(ident)).status == "MACHINE"
        assert db.scalar(select(func.count()).select_from(CallEvent).where(CallEvent.attempt_id == UUID(ident), CallEvent.event == "amd_result")) == 1


def test_amd_is_disabled_by_default_and_unsolicited_results_are_ignored(factory, callback):
    worker, ident = start(factory, callback)
    emit(worker, ident, phase="started")
    emit(worker, ident)
    with factory() as db:
        assert db.get(AnswerDetection, UUID(ident)) is None
    assert not any("ATS_AMD_" in value for value in callback["provider"].originates[-1]["Variable"])


@pytest.mark.parametrize("late", [False, True])
def test_legacy_hangup_during_amd_is_a_finished_call_without_inventing_a_bridge(factory, amd_call, late):
    worker, ident = answered(factory, amd_call)
    if not late:
        emit(worker, ident, status="HANGUP", cause="CHANNEL_HANGUP")
    result(worker, ident)
    native(worker, "customer", "Hangup")
    native(worker, "operator", "Hangup")
    if late:
        emit(worker, ident, status="HANGUP", cause="CHANNEL_HANGUP")
    with factory() as db:
        attempt = db.get(Attempt, UUID(ident))
        assert attempt.status == "failed" and attempt.reason == "customer_ended_during_amd"
        assert attempt.bridged_at is None
        assert db.get(Operator, amd_call["operator_id"]).status == "free"


def test_amd_profile_is_tenant_scoped_validated_and_does_not_enable_live_calls(factory, tenants, logged):
    values = {"amd_enabled": True, "amd_total_analysis_ms": 3000, "amd_greeting_ms": 2000}
    assert logged.post("/api/v2/settings/raw", json={"provider_config": {"ami": values}}).status_code == 200
    with factory() as db:
        config = settings_for_tenant(db, tenants[0])
        assert config.ami_amd_enabled and config.ami_amd_total_analysis_ms == 3000
        assert not config.live_calls_enabled
        assert not settings_for_tenant(db, tenants[1]).ami_amd_enabled
    for value in ["1)Hangup(", True, 0, 10001, 1.5]:
        response = logged.post("/api/v2/settings/raw", json={"provider_config": {"ami": {"amd_total_analysis_ms": value}}})
        assert response.status_code == 422


@pytest.fixture
def observations(factory, history):
    with factory.begin() as db:
        for index, status, cause in [(0, "HUMAN", "HUMAN-800-800"), (1, "MACHINE", "LONGGREETING-1600-1500"),
                                     (5, "NOTSURE", "TOOLONG-5000"), (6, "scheduled", "")]:
            db.add(AnswerDetection(attempt_id=UUID(history["ids"][index]), tenant_id=history["tenant"],
                status=status, cause=cause, parameters={}, endpoint="PJSIP/mcm-cli-9990000101-",
                started_at=WHEN if status != "scheduled" else None,
                finished_at=WHEN + timedelta(seconds=1) if status != "scheduled" else None))
    return history


def test_pool_robot_share_and_coverage_exclude_unknown_and_unchecked_answers(logged, observations):
    report = logged.get("/api/v2/analytics", params={**PERIOD, "min_attempts": 2}).json()
    rows = {row["number"]: row for row in report["by_number"]}
    a, b = [rows[number] for number in observations["numbers"][:2]]
    assert a["network_answers"] == 2 and a["amd_humans"] == 1 and a["amd_robots"] == 1
    assert a["amd_robot_share"] == 50 and a["amd_coverage"] == 100 and a["amd_eligible"]
    assert b["amd_unknown"] == 1 and b["amd_robot_share"] is None and not b["amd_eligible"]
    assert b["amd_coverage"] == 50
    pool = report["pool_summary"]
    assert pool["network_answers"] == 5 and pool["amd_checked"] == 3
    assert pool["amd_robot_share"] == 50 and pool["amd_coverage"] == 60
    assert report["summary"]["total"] == 11


def test_answer_type_filter_is_identical_in_journal_report_and_exports(logged, observations):
    filters = {**PERIOD, "answer_type": "robot"}
    get = logged.get("/api/v2/calls", params=filters).json()
    post = logged.post("/api/v2/calls", json=filters).json()
    assert get["total"] == post["total"] == 1
    assert get["calls"][0]["id"] == post["calls"][0]["id"] == observations["ids"][1]
    response = logged.get("/api/v2/export/calls.csv", params=filters)
    rows = list(csv.DictReader(io.StringIO(response.text.lstrip("\ufeff")), delimiter=";"))
    assert len(rows) == 1 and rows[0]["answer_type"] == "robot" and rows[0]["amd_status"] == "MACHINE"
    report = logged.get("/api/v2/analytics", params=filters).json()
    assert report["summary"]["total"] == 1 and report["pool_summary"]["amd_robots"] == 1
    response = logged.get("/api/v2/export/analytics.csv", params=filters)
    assert response.status_code == 200 and "amd_robot_share" in response.text


def test_unchecked_history_does_not_become_human_or_zero_robot_rate(logged, history):
    report = logged.get("/api/v2/analytics", params=PERIOD).json()
    assert report["pool_summary"]["amd_robot_share"] is None
    assert report["pool_summary"]["amd_checked"] == 0
    calls = logged.get("/api/v2/calls", params={**PERIOD, "answer_type": "not_checked"}).json()
    assert calls["total"] == 11 and all(call["answer_type"] == "not_checked" for call in calls["calls"])


def test_missing_final_observation_is_unknown_without_fabricating_an_amd_result(logged, history, factory):
    with factory.begin() as db:
        db.add(AnswerDetection(attempt_id=UUID(history["ids"][1]), tenant_id=history["tenant"],
                              status="checking", started_at=WHEN, parameters={}, endpoint="PJSIP/fixture-"))
    data = logged.get("/api/v2/calls", params={**PERIOD, "answer_type": "unknown"}).json()
    assert data["total"] == 1
    call = data["calls"][0]
    assert call["amd_status"] == "checking" and call["amd_finished_at"] is None
    report = logged.get("/api/v2/analytics", params=PERIOD).json()
    assert report["pool_summary"]["amd_unknown"] == 1 and report["pool_summary"]["amd_checking"] == 0


def test_amd_results_do_not_quarantine_caller_numbers(factory, logged, observations):
    logged.get("/api/v2/analytics", params=PERIOD)
    with factory() as db:
        assert all(not number.quarantined for number in db.scalars(select(CallerNumber)))


def test_amd_installer_upgrades_published_v3_and_preserves_every_other_context(tmp_path):
    spec = importlib.util.spec_from_file_location("amd_installer", Path(__file__).parents[1] / "scripts/install-amd.py")
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    legacy = (Path(__file__).parent / "fixtures/mobile-callback-v3.conf").read_text()
    original = "[ats-beta]\n" + installer.OLD_DIAL + "\n[ats-beta-answer]\n" + installer.OLD_RECORD + "\n[custom-context]\nexten => s,1,Hangup()\n\n" + legacy
    path = tmp_path / "extensions.conf"
    path.write_text(original)
    backup = installer.install(path)
    assert backup.read_text() == original and backup.stat().st_mode & 0o777 == 0o600
    assert "[custom-context]\nexten => s,1,Hangup()" in path.read_text()
    assert installer.NEW_DIAL in path.read_text() and "[ats-beta-amd]" in path.read_text()
    assert installer.NEW_RECORD in path.read_text()
    assert installer.install(path) is None
    path.write_text(original.replace("State: ready", "State: custom_ready"))
    with pytest.raises(ValueError, match="Existing callback"):
        installer.install(path)
    path.write_text(original.replace(installer.OLD_RECORD, installer.OLD_RECORD.replace(".wav)", ".wav,m)")))
    with pytest.raises(ValueError, match="media recording differs"):
        installer.install(path)


@pytest.mark.parametrize("version", [4, 5, 6, 7])
def test_amd_installer_replaces_published_versions_without_other_changes(tmp_path, version):
    spec = importlib.util.spec_from_file_location("amd_installer", Path(__file__).parents[1] / "scripts/install-amd.py")
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    prefix = "[ats-beta]\n" + installer.NEW_DIAL + "\n[ats-beta-answer]\n" + installer.NEW_RECORD + "\n[custom]\nexten => s,1,Hangup()\n\n"
    original = prefix + (Path(__file__).parent / f"fixtures/mobile-callback-v{version}.conf").read_text()
    path = tmp_path / "extensions.conf"
    path.write_text(original)
    backup = installer.install(path)
    assert backup.read_text() == original
    updated = path.read_text()
    assert updated.startswith(prefix) and "[ats-beta-amd-spy]" in updated and "Answer(0,i)" in updated
    assert "av(__ATS_ATTEMPT_ID=" in updated and "ChanSpy(${ATS_AMD_TARGET_ID},qouES)" in updated
    assert installer.install(path) is None


@pytest.mark.parametrize("problem", ["active_call", "missing_spy", "check_only"])
def test_amd_installation_checks_readiness_before_writing_dialplan(tmp_path, monkeypatch, problem):
    spec = importlib.util.spec_from_file_location("amd_installer", Path(__file__).parents[1] / "scripts/install-amd.py")
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    original = "[ats-beta]\n" + installer.OLD_DIAL + "\n[ats-beta-answer]\n" + installer.OLD_RECORD + "\n"
    path = tmp_path / "extensions.conf"
    path.write_text(original)
    monkeypatch.setattr("sys.argv", ["install-amd.py", "--dialplan-file", str(path)])
    monkeypatch.setattr(installer.os, "geteuid", lambda: 0)
    def run(args, **_kwargs):
        action = args[-1]
        if action == "core show channels count":
            output = "1 active channels\n" if problem == "active_call" else "0 active channels\n"
        elif action == "core show application ChanSpy" and problem == "missing_spy":
            output = "No such application"
        else:
            output = f"'{action.rsplit(' ', 1)[-1]}'\n[Syntax]\n"
        return SimpleNamespace(returncode=0, stdout=output)
    monkeypatch.setattr(installer.subprocess, "run", run)
    monkeypatch.setattr(installer.callback, "install_audio", lambda: pytest.fail("must not touch directories"))
    if problem == "check_only":
        monkeypatch.setattr("sys.argv", ["install-amd.py", "--check", "--dialplan-file", str(path)])
        assert installer.main() is None
    else:
        with pytest.raises(SystemExit) as error:
            installer.main()
        assert error.value.code == 1
    assert path.read_text() == original
    assert list(tmp_path.iterdir()) == [path]
