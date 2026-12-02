"""Loopback-only real Asterisk/AMD; synthetic audio tests plumbing, not detection accuracy."""

import subprocess
import time
from uuid import UUID

import pytest
from callback_smoke import native_asterisk as native_asterisk_fixture
from sqlalchemy import select
from test_mobile_callback import start

from ats.config import settings
from ats.models import AnswerDetection, Attempt, Campaign, Operator
from ats.workers import Worker

native_asterisk = native_asterisk_fixture


@pytest.mark.parametrize("native_asterisk,status", [("amd_human", "HUMAN"), ("amd_machine", "MACHINE"),
    ("amd_unsure", "NOTSURE"), ("amd_hangup", "HANGUP"), ("amd_missing", "UNAVAILABLE")], indirect=["native_asterisk"])
def test_real_amd_observes_customer_and_preserves_original_call(factory, callback, native_asterisk, status, monkeypatch):
    for key, value in {"ATS_AMI_AMD_ENABLED": "true", "ATS_AMI_AMD_GREETING_MS": "1000",
        "ATS_AMI_AMD_AFTER_GREETING_SILENCE_MS": "350", "ATS_AMI_AMD_TOTAL_ANALYSIS_MS": "1500",
        "ATS_AMI_AMD_INITIAL_SILENCE_MS": "1000", "ATS_AMI_AMD_MIN_WORD_MS": "50",
        "ATS_AMI_AMD_MAX_WORDS": "50", "ATS_AMI_RECORD_CALLS": "false" if status in {"NOTSURE", "UNAVAILABLE"} else "true"}.items():
        monkeypatch.setenv(key, value)
    settings.cache_clear()
    worker, ident = start(factory, callback)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        worker.call_control()
        worker.inbox()
        with factory() as db:
            call = db.get(Attempt, UUID(ident))
            if call.status in {"completed", "failed"}:
                break
        time.sleep(.05)
    with factory() as db:
        call = db.get(Attempt, UUID(ident))
        detection = db.get(AnswerDetection, call.id)
        assert detection.status == status, (detection.status, detection.cause)
        assert detection.started_at and detection.finished_at
        assert db.get(Operator, callback["operator_id"]).status == "free"
        assert call.status == ("failed" if status == "HANGUP" else "completed"), (call.status, call.reason)
        if status != "HANGUP":
            assert call.bridged_at and call.bridge_ended_at
        else:
            assert not call.bridged_at and call.reason == "customer_ended_during_amd"
    path = f"/var/spool/asterisk/monitor/ats-beta/{ident}.wav"
    if status not in {"NOTSURE", "UNAVAILABLE"}:
        recording = subprocess.check_output(["docker", "exec", native_asterisk, "cat", path])
        assert recording.startswith(b"RIFF") and len(recording) > 1000
    else:
        assert subprocess.run(["docker", "exec", native_asterisk, "test", "!", "-e", path]).returncode == 0


@pytest.mark.parametrize("native_asterisk", ["amd_hangup"], indirect=True)
def test_real_standard_customer_hangup_during_amd_releases_call(factory, callback, native_asterisk, monkeypatch, tmp_path):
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
            if call.status in {"completed", "failed"}:
                break
        time.sleep(.05)
    with factory() as db:
        assert db.get(AnswerDetection, ident).status == "HANGUP"
        call = db.get(Attempt, ident)
        assert (call.status, call.reason) == ("failed", "customer_ended_during_amd")
