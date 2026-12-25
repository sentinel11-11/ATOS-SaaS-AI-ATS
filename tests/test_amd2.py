import csv
import io
import math
import os
import time
import wave
from array import array
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from test_amd import amd_call as amd_fixture
from test_amd import answered, emit_parallel
from test_mobile_callback import callback as callback_fixture
from test_mobile_callback import native, result
from test_personal_call_visibility import login
from test_personal_call_visibility import personal as personal_fixture

from ats.amd import shadow_ready
from ats.amd2 import RATE, analyze, phrase_match
from ats.amd2_worker import tick
from ats.config import settings
from ats.models import AnswerDetection, Attempt, Operator

personal, callback, amd_call = personal_fixture, callback_fixture, amd_fixture


def silence(ms):
    return bytes(ms * 16)


def tone(ms, hz=425):
    return array(
        "h", (int(4500 * math.sin(2 * math.pi * hz * i / RATE)) for i in range(ms * 8))
    ).tobytes()


def voice(ms):
    # Synthetic harmonics, no speech or recordings from the working ATS.
    return array(
        "h", (int(3500 * math.sin(i * 0.175) + 1800 * math.sin(i * 0.52)) for i in range(ms * 8))
    ).tobytes()


def dialogue():
    return (voice(600) + silence(1000) + voice(600), silence(800) + voice(600) + silence(800))


def test_signal_diagnostics_do_not_treat_missing_audio_as_a_machine_or_human():
    rx, tx = dialogue()
    assert analyze(rx, tx)["label"] == "human"
    for a, b, reason in [
        (silence(2000), silence(2000), "silence"),
        (silence(2000), voice(2000), "operator_only"),
        (voice(2000), silence(2000), "customer_only"),
        (tone(1000), voice(1000), "tone"),
        (tone(1000) + silence(4000) + tone(1000), voice(6000), "ringback"),
        ((tone(320) + silence(320)) * 3, voice(1920), "busy_tone"),
        (rx, rx, "overlap"),
        (rx, b"", "insufficient_audio"),
        (rx[:800], tx[:800], "insufficient_audio"),
    ]:
        result = analyze(a, b)
        assert (result["label"], result["reason"]) == ("unknown", reason)
    assert analyze(voice(6000), silence(2000) + voice(1000) + silence(3000))["label"] == "robot"
    assert analyze(silence(21000) + rx, silence(21000) + tx)["window_ms"] == 20000


def test_local_phrases_use_only_customer_audio_and_allow_a_later_human():
    words = [
        dict(word=w, conf=0.93, start=i * 0.3, end=(i + 1) * 0.3)
        for i, w in enumerate(["голосовой", "помощник"])
    ]
    assert phrase_match(words) == ("assistant", 15)
    assert phrase_match([words[0], {**words[1], "conf": 0.65}]) is None
    assert phrase_match([words[0], {**words[1], "end": 10}]) is None
    calls = []

    def asr(data):
        calls.append(data)
        return phrase_match(words)

    rx, tx = dialogue()
    result = analyze(voice(600) + silence(600) + rx, silence(1200) + tx, asr)
    assert result["reason"] == "human_after_automation" and result["label"] == "human"
    assert calls == [voice(600) + silence(600) + rx]
    assert "голосовой" not in str(result)
    assert analyze(voice(1600), silence(1600), asr)["label"] == "robot"
    result = analyze(rx, tx, lambda _: 1 / 0)
    assert result["asr"] == "error" and result["label"] == "human"


def _file(path, audio, age=20):
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        stream.writeframes(audio)
    os.utime(path, (time.time() - age, time.time() - age))


def configure(tmp_path, monkeypatch):
    folder = tmp_path / "amd2"
    folder.mkdir()
    monkeypatch.setenv("ATS_ASTERISK_RECORDINGS_DIR", str(tmp_path))
    monkeypatch.setenv("ATS_AMI_AMD2_ENABLED", "true")
    monkeypatch.setenv("ATS_AMI_RECORD_CALLS", "true")
    monkeypatch.setattr(
        "ats.amd2_worker.shutil.disk_usage", lambda _: SimpleNamespace(free=8 * 1024**3)
    )
    settings.cache_clear()
    return folder


def test_expired_or_missing_heartbeat_and_low_disk_keep_the_original_path(
    amd_call, tmp_path, monkeypatch, factory
):
    folder = configure(tmp_path, monkeypatch)
    config = settings()
    assert not shadow_ready(config)
    assert tick(factory, config) == 0
    assert shadow_ready(config)
    assert not shadow_ready(config.model_copy(update={"ami_record_calls": False}))
    assert not shadow_ready(config.model_copy(update={"telephony_tenant_id": uuid4()}))
    marker = folder / f".ready-{config.telephony_tenant_id}"
    os.utime(marker, (time.time() - 45, time.time() - 45))
    assert not shadow_ready(config)
    marker.touch()
    monkeypatch.setattr("ats.amd2_worker.shutil.disk_usage", lambda _: SimpleNamespace(free=1024))
    tick(factory, config)
    assert not shadow_ready(config)
    _, ident = answered(factory, amd_call, parallel=True)
    variables = amd_call["provider"].originates[-1]["Variable"]
    assert "__ATS_AMD2=1" not in variables and "__ATS_AMD_ENABLED=1" in variables
    with factory() as db:
        assert db.get(AnswerDetection, UUID(ident)).parameters["amd2_capture"] == "offline"


@pytest.mark.parametrize("broken", [False, True])
def test_tick_is_post_call_only_idempotent_and_preserves_classic_and_manual(
    amd_call, tmp_path, monkeypatch, factory, logged, broken
):
    folder = configure(tmp_path, monkeypatch)
    config = settings()
    tick(factory, config)
    worker, ident = answered(factory, amd_call, parallel=True)
    emit_parallel(worker, ident, status="MACHINE")
    assert "__ATS_AMD2=1" in amd_call["provider"].originates[-1]["Variable"]
    url = f"/api/v2/calls/{ident}"
    assert logged.post(url + "/amd-review", json={"label": "human"}).status_code == 409
    rx, tx = dialogue()
    first, second = folder / f"{ident}.rx.wav", folder / f"{ident}.tx.wav"
    _file(first, rx)
    _file(second, tx)
    mixed = tmp_path / f"{ident}.wav"
    mixed.write_bytes(b"mixed")
    unrelated = folder / "other.wav"
    unrelated.write_bytes(b"other")
    assert tick(factory, config) == 0 and first.exists()
    for role in ("operator", "customer"):
        native(worker, role, "BridgeEnter")
    result(worker, ident)
    for role in ("operator", "customer"):
        native(worker, role, "BridgeLeave")
        native(worker, role, "Hangup")
    assert (
        logged.post(url + "/amd-review", json={"label": "human"}).json()["amd_verified"] == "human"
    )
    if broken:
        first.write_bytes(b"invalid")
    first.touch()
    assert tick(factory, config) == 0
    os.utime(first, (time.time() - 20, time.time() - 20))
    assert tick(factory, config) == 1
    assert not first.exists() and not second.exists()
    assert mixed.read_bytes() == b"mixed" and unrelated.exists()
    _file(first, silence(500))
    _file(second, silence(500))
    assert tick(factory, config) == 1
    with factory() as db:
        assert db.get(Attempt, UUID(ident)).status == "completed"
        assert db.get(Operator, amd_call["operator_id"]).status == "free"
        d = db.get(AnswerDetection, UUID(ident))
        assert d.status == "MACHINE" and d.parameters["observer"]["mode"] == "parallel"
    call = logged.get(url + "/timeline").json()["call"]
    assert call["amd_verified"] == "human" and call["answer_type"] == "robot"
    assert call["amd2_reason"] == ("invalid_audio" if broken else "dialogue")
    assert call["amd2_label"] == ("" if broken else "human")


def test_worker_ignores_symlinks_and_expires_only_recognized_stale_tracks(
    amd_call, tmp_path, monkeypatch, factory
):
    folder = configure(tmp_path, monkeypatch)
    original = tmp_path / "original.wav"
    _file(original, silence(300), age=14400)
    link = folder / f"{uuid4()}.rx.wav"
    link.symlink_to(original)
    orphan = folder / f"{uuid4()}.tx.wav"
    _file(orphan, silence(300), age=14400)
    assert tick(factory, settings()) == 1
    assert link.is_symlink() and original.exists() and not orphan.exists()


def test_personal_reviews_and_paired_admin_quality(client, factory, personal):
    alice, bob = personal["alice"]["attempts"], personal["bob"]["attempts"]
    with factory.begin() as db:
        for ident, label in zip(alice + bob, ("human", "unknown", "robot", "unknown"), strict=True):
            db.add(
                AnswerDetection(
                    attempt_id=ident,
                    tenant_id=personal["tenant"],
                    status="MACHINE",
                    parameters={
                        "amd2_capture": "requested",
                        "amd2": {"label": label, "reason": "fixture", "version": "2.0-r1"},
                    },
                    endpoint="PJSIP/test-",
                )
            )

    def review(ident, label):
        return client.post(f"/api/v2/calls/{ident}/amd-review", json={"label": label})

    def quality():
        return client.get("/api/v2/analytics", params=personal["period"]).json()["amd2_quality"]

    login(client, personal, "alice")
    assert review(bob[0], "human").status_code == 404
    assert review(alice[0], "bad").status_code == 422
    assert review(alice[0], "human").json()["amd_operator"] == "human"
    assert quality()["analyzed"] == 2 and quality()["paired"] == 0
    assert client.post("/api/v2/calls", json={"amd2_filter": "unreviewed"}).json()["total"] == 1
    login(client, personal, "admin")
    assert quality()["models"][0]["accuracy"] is None
    assert client.get("/api/v2/calls", params={"amd2_filter": "disagree"}).json()["total"] == 3
    assert client.get("/api/v2/calls", params={"amd2_filter": "unreviewed"}).json()["total"] == 4
    for ident, verified in zip(alice + bob, ("human", "human", "robot", "silence"), strict=True):
        assert review(ident, verified).json()["amd_verified"] == verified
    stats = quality()
    assert (stats["analyzed"], stats["verified"], stats["paired"]) == (4, 4, 3)
    classic, shadow = stats["models"]
    assert classic["missed_human"] == 2 and classic["accuracy"] == 33.3
    assert shadow["abstained"] == 1 and shadow["accuracy"] == 100 and shadow["coverage"] == 66.7
    login(client, personal, "alice")
    assert review(alice[0], "unknown").status_code == 200
    assert quality()["paired"] == 2 and quality()["models"][0]["missed_human"] == 2
    params = {**personal["period"], "include_amd2": True}
    exported = client.get("/api/v2/export/calls.csv", params=params)
    rows = list(csv.DictReader(io.StringIO(exported.text.lstrip("\ufeff")), delimiter=";"))
    assert not any(row["id"] == str(bob[0]) for row in rows)
    item = next(row for row in rows if row["id"] == str(alice[0]))
    assert item["amd_operator"] == "unknown" and item["amd_verified"] == "human"
    assert item["amd2_version"] == "2.0-r1"
    subset = client.get("/api/v2/export/calls.csv", params={**params, "amd2_filter": "unknown"})
    assert str(alice[1]) in subset.text and str(alice[0]) not in subset.text


def test_optional_recognizer_resamples_locally_and_keeps_only_the_phrase(monkeypatch):
    import sys

    from ats.amd2 import local_recognizer

    chunks = []

    class FakeRecognizer:
        def __init__(self, path, rate):
            assert path == "/local/model" and rate == 16000

        def SetWords(self, enabled):
            assert enabled

        def AcceptWaveform(self, chunk):
            chunks.append(chunk)
            return len(chunks) == 1

        def Result(self):
            return '{"result":[{"word":"оставьте","start":0,"end":0.4,"conf":0.92}]}'

        def FinalResult(self):
            return '{"result":[{"word":"сообщение","start":0.4,"end":0.8,"conf":0.97}]}'

    monkeypatch.setitem(
        sys.modules,
        "vosk",
        SimpleNamespace(
            KaldiRecognizer=FakeRecognizer, SetLogLevel=lambda _: None, Model=lambda path: path
        ),
    )
    pcm = voice(1000)
    answer = analyze(pcm, silence(1000), local_recognizer("/local/model"))
    assert sum(map(len, chunks)) == len(pcm) * 2
    assert answer["reason"] == "voicemail" and answer["label"] == "robot"
    assert "сообщение" not in str(answer)


def test_enablement_is_tenant_scoped_and_independent_from_legacy_amd(factory, tenants, logged):
    from ats.connections import settings_for_tenant

    values = {"amd_enabled": False, "amd2_enabled": True, "record_calls": False}
    assert (
        logged.post("/api/v2/settings/raw", json={"provider_config": {"ami": values}}).status_code
        == 200
    )
    with factory() as db:
        cfg = settings_for_tenant(db, tenants[0])
        assert cfg.ami_amd2_enabled and not cfg.ami_amd_enabled and not cfg.ami_record_calls
        assert not settings_for_tenant(db, tenants[1]).ami_amd2_enabled
    assert not shadow_ready(cfg)
