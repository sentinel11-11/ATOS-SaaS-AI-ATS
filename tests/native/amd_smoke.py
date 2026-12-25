"""Loopback-only real Asterisk/AMD; synthetic audio tests plumbing, not detection accuracy."""

import json
import subprocess
import time
from datetime import timedelta
from uuid import UUID

import pytest
from callback_smoke import native_asterisk as native_asterisk_fixture
from sqlalchemy import select
from test_mobile_callback import start

from ats.config import settings
from ats.models import AnswerDetection, Attempt, Campaign, InboundCall, Operator
from ats.workers import Worker

native_asterisk = native_asterisk_fixture


@pytest.mark.parametrize("native_asterisk,status", [("amd_human", "HUMAN"), ("amd_machine", "MACHINE"),
    ("amd_unsure", "NOTSURE"), ("amd_hangup", "HANGUP"), ("amd_missing", "UNAVAILABLE"),
    ("amd_silent", "MACHINE"), ("amd_parallel", "NOTSURE"), ("amd_spy_missing", "UNKNOWN"),
    ("amd_originate_missing", "UNAVAILABLE")], indirect=["native_asterisk"])
def test_real_amd_observes_customer_and_preserves_original_call(factory, callback, native_asterisk, status, monkeypatch, request, tmp_path):
    mode = request.node.callspec.params["native_asterisk"]
    values = {"ATS_AMI_AMD_ENABLED": "true", "ATS_AMI_AMD_GREETING_MS": "1000",
        "ATS_AMI_AMD_AFTER_GREETING_SILENCE_MS": "350", "ATS_AMI_AMD_TOTAL_ANALYSIS_MS": "1500",
        "ATS_AMI_AMD_INITIAL_SILENCE_MS": "1000", "ATS_AMI_AMD_MIN_WORD_MS": "50",
        "ATS_AMI_AMD_MAX_WORDS": "50", "ATS_AMI_RECORD_CALLS": "false" if status in {"NOTSURE", "UNAVAILABLE"} else "true"}
    shadow = mode in {"amd_human", "amd_silent", "amd_unsure", "amd_machine"}
    if shadow:
        (tmp_path / "amd2").mkdir()
        (tmp_path / "amd2" / f".ready-{callback['tenant_id']}").touch()
        values.update(ATS_AMI_AMD2_ENABLED="true", ATS_ASTERISK_RECORDINGS_DIR=str(tmp_path))
    if mode == "amd_parallel":
        values.update(ATS_AMI_AMD_GREETING_MS="10000", ATS_AMI_AMD_TOTAL_ANALYSIS_MS="5000",
                      ATS_AMI_AMD_INITIAL_SILENCE_MS="5000", ATS_AMI_AMD_MAX_WORD_MS="10000")
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    settings.cache_clear()
    worker, ident = start(factory, callback)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        worker.call_control()
        worker.inbox()
        with factory() as db:
            call = db.get(Attempt, UUID(ident))
            detection = db.get(AnswerDetection, call.id)
            if call.status in {"completed", "failed"} and (detection.finished_at or mode == "amd_spy_missing"):
                break
        time.sleep(.05)
    with factory() as db:
        call = db.get(Attempt, UUID(ident))
        detection = db.get(AnswerDetection, call.id)
        if mode == "amd_spy_missing":
            assert detection.status in {"scheduled", "checking", "HANGUP", "NOTSURE", "UNAVAILABLE"}
        else:
            assert detection.status == status, (detection.status, detection.cause)
            assert detection.started_at and detection.finished_at
        if mode not in {"amd_spy_missing", "amd_originate_missing"}:
            assert detection.parameters["observer"]["mode"] == "parallel"
        assert db.scalar(select(InboundCall)) is None
        assert db.get(Operator, callback["operator_id"]).status == "free"
        assert call.status == "completed", (call.status, call.reason)
        assert call.bridged_at and call.bridge_ended_at
        if mode == "amd_silent":
            assert detection.cause.startswith("INITIALSILENCE"), detection.cause
        if mode == "amd_parallel":
            assert detection.finished_at - call.bridged_at > timedelta(seconds=4)
    peer = json.loads(subprocess.check_output(["docker", "exec", native_asterisk, "cat", "/tmp/peer-state.json"], text=True))
    assert [row["role"] for row in peer["invites"]] == ["operator", "customer"]
    if mode not in {"amd_silent", "amd_hangup"}:
        assert peer["media_received"] == {"operator": True, "customer": True}
        assert peer["first_customer_audio_delay_ms"] < 700, peer
        print("customer audio delay ms", mode, peer["first_customer_audio_delay_ms"])
    driver = worker.driver("multicom_ami", callback["tenant_id"])
    for _ in range(30):
        remaining = driver.channels()
        if not remaining:
            break
        time.sleep(.05)
    assert remaining == [], remaining
    base = "/var/spool/asterisk/monitor/ats-beta"
    for side in ("rx", "tx"):
        split = f"{base}/amd2/{ident}.{side}.wav"
        if shadow and mode != "amd_unsure":
            clip = subprocess.check_output(["docker", "exec", native_asterisk, "cat", split])
            assert clip.startswith(b"RIFF") and len(clip) > 1000
            (tmp_path / "amd2" / f"{ident}.{side}.wav").write_bytes(clip)
        else:
            assert subprocess.run(["docker", "exec", native_asterisk, "test", "!", "-e", split]).returncode == 0
    if shadow and mode != "amd_unsure":
        import os

        from ats.amd2_worker import tick

        for file in (tmp_path / "amd2").glob("*.wav"):
            os.utime(file, (time.time()-30, time.time()-30))
        assert tick(factory, settings()) == 1
        with factory() as db:
            detection = db.get(AnswerDetection, UUID(ident))
            assert detection.status == status
            analysis = detection.parameters["amd2"]
            assert analysis["label"] in ("human", "robot", "unknown")
            if mode == "amd_silent":
                assert detection.status == "MACHINE" and analysis["label"] == "unknown"
                assert analysis["customer_ms"] == 0
                print("silent fixture", detection.status, analysis)
        assert not list((tmp_path / "amd2").glob("*.wav"))
    path = f"{base}/{ident}.wav"
    if status not in {"NOTSURE", "UNAVAILABLE"} and mode != "amd_spy_missing":
        recording = subprocess.check_output(["docker", "exec", native_asterisk, "cat", path])
        assert recording.startswith(b"RIFF") and len(recording) > 1000
        if mode in {"amd_human", "amd_machine"}:
            assert len(recording) > 64000  # Recorder outlives the short-lived observer.
    else:
        assert subprocess.run(["docker", "exec", native_asterisk, "test", "!", "-e", path]).returncode == 0


@pytest.mark.parametrize("native_asterisk", ["amd_hangup"], indirect=True)
def test_real_standard_customer_hangup_with_parallel_amd_releases_call(factory, callback, native_asterisk, monkeypatch, tmp_path):
    monkeypatch.setenv("ATS_AMI_AMD_ENABLED", "true")
    monkeypatch.setenv("ATS_MEDIA_ENABLED", "true")
    (tmp_path / "media").mkdir()
    monkeypatch.setenv("ATS_MEDIA_DIR", str(tmp_path / "media"))
    settings.cache_clear()
    with factory.begin() as db:
        db.get(Campaign, callback["campaign_id"]).mode = "inform"
    worker = Worker(factory)
    worker.schedule()
    with factory() as db:
        attempt = db.scalar(select(Attempt))
        ident = attempt.id
        assert attempt.call_flow == "standard"
    assert worker.telephony()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        worker.inbox()
        with factory() as db:
            call = db.get(Attempt, ident)
            detection = db.get(AnswerDetection, ident)
            if call.status in {"completed", "failed"} and detection.finished_at:
                break
        time.sleep(.05)
    with factory() as db:
        assert db.get(AnswerDetection, ident).status == "HANGUP"
        call = db.get(Attempt, ident)
        assert call.status in {"completed", "failed"} and call.ended_at
        assert call.reason != "customer_ended_during_amd"
