"""Standalone, optional AMD 2.0 worker. Never consumes telephony jobs."""

import logging
import os
import re
import shutil
import stat
import time
import wave
from pathlib import Path
from uuid import UUID

from sqlalchemy import select, text

from ats.amd2 import RATE, VERSION, WINDOW_SECONDS, analyze, local_recognizer
from ats.config import settings
from ats.db import session_factory
from ats.models import AnswerDetection, Attempt, Tenant

_PAIR = re.compile(r"([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})\.(rx|tx)\.wav")
MIN_FREE = 4 * 1024**3
MAX_SPOOL = 1024**3
SETTLE = 10
EXPIRE = 3 * 3600
log = logging.getLogger("ats.amd2")


def _pcm(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("invalid input")
        with wave.open(stream, "rb") as audio:
            if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (RATE, 1, 2):
                raise ValueError("unsupported format")
            frames = min(RATE * WINDOW_SECONDS, audio.getnframes())
            data = audio.readframes(frames)
            if not frames or len(data) != frames * 2:
                raise ValueError("incomplete input")
            return data


def _process(factory, tenant, ident, paths, age, recognize):
    with factory() as db:
        row = db.execute(
            select(Attempt.status, Attempt.ended_at, AnswerDetection.parameters)
            .join(AnswerDetection, AnswerDetection.attempt_id == Attempt.id)
            .where(
                Attempt.id == ident,
                Attempt.tenant_id == tenant,
                AnswerDetection.tenant_id == tenant,
                Attempt.route == "multicom_ami",
                Attempt.call_flow.in_(("mobile_callback", "browser_callback")),
            )
        ).first()
    if not row or row.parameters.get("amd2_capture") != "requested":
        return False
    if row.status not in {"completed", "failed"} or not row.ended_at:
        return False
    if "amd2" in row.parameters:
        return True  # A previous commit succeeded, but cleanup was interrupted.
    if len(paths) < 2 and age < 60:
        return False
    try:
        if len(paths) != 2:
            raise ValueError("missing track")
        result = analyze(_pcm(paths["rx"]), _pcm(paths["tx"]), recognize)
    except (ValueError, EOFError, wave.Error):
        result = dict(version=VERSION, label="", reason="invalid_audio")
    # No locks while opening audio or recognizing speech. Never write call state.
    with factory.begin() as db:
        db.execute(text("SET LOCAL lock_timeout = '500ms'"))
        detection = db.scalar(
            select(AnswerDetection)
            .where(
                AnswerDetection.attempt_id == ident,
                AnswerDetection.tenant_id == tenant,
            )
            .with_for_update()
        )
        if detection and "amd2" not in detection.parameters:
            detection.parameters = {**detection.parameters, "amd2": result}
    return True


def tick(factory, config, recognize=None):
    tenant = config.telephony_tenant_id
    folder = Path(config.asterisk_recordings_dir) / "amd2"
    if not tenant or folder.resolve() != folder or not folder.is_dir():
        raise ValueError("A local telephony tenant and a dedicated directory are required")
    marker = folder / f".ready-{tenant}"
    pairs, modified, total = {}, {}, 0
    now = time.time()
    for path in folder.iterdir():
        match = _PAIR.fullmatch(path.name)
        if not match:
            continue
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            continue
        ident = UUID(match[1])
        pairs.setdefault(ident, {})[match[2]] = path
        modified[ident] = max(info.st_mtime, modified.get(ident, 0))
        total += info.st_size
    with factory() as db:
        channels = db.scalar(select(Tenant.max_channels).where(Tenant.id == tenant))
    if not channels:
        raise ValueError("Unknown telephony tenant")
    # Already running MixMonitors cannot be stopped by this worker. Leave room
    # for the entire call horizon, including the primary WAV and its archive.
    reserve = channels * config.callback_max_seconds * RATE * 2 * 4
    healthy = total < MAX_SPOOL and shutil.disk_usage(folder).free >= MIN_FREE + reserve
    if not healthy:
        marker.unlink(missing_ok=True)
    done = 0
    for ident in sorted(pairs, key=modified.get):
        age = now - modified[ident]
        if age < SETTLE:
            break
        paths = pairs[ident]
        try:
            if age >= EXPIRE or _process(factory, tenant, ident, paths, age, recognize):
                for path in paths.values():
                    path.unlink(missing_ok=True)
                done += 1
        except OSError as exc:
            healthy = False
            log.warning("AMD2 storage error (%s)", type(exc).__name__)
        if done >= 12:
            break
    if healthy:
        # Never follow a symlink when publishing readiness.
        fd = os.open(marker, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            os.utime(fd)
        finally:
            os.close(fd)
    else:
        marker.unlink(missing_ok=True)
    return done


def main():
    logging.basicConfig(level=logging.INFO)
    config, factory = settings(), session_factory()
    model = os.getenv("RATS_AMD2_VOSK_MODEL")
    recognize = local_recognizer(model) if model else None
    while True:
        try:
            count = tick(factory, config, recognize)
        except Exception as exc:
            # No payloads, paths, SQL parameters or audio in the log.
            log.error("AMD2 cycle failed (%s)", type(exc).__name__)
            count = 0
        time.sleep(1 if count >= 12 else 5)


if __name__ == "__main__":
    main()
