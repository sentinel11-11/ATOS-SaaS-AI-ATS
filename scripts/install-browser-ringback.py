"""Upgrade published callback contexts to provide audible ringback before customer answer."""

import importlib.util
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("callback_installer", Path(__file__).with_name("install-mobile-callback.py"))
callback = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(callback)


def install(paths):
    pending = []
    found = False
    for path in paths:
        if path.is_symlink():
            raise callback.InstallationError("Dialplan must not be a symbolic link")
        if not path.exists():
            continue
        if not path.is_file():
            raise callback.InstallationError("Select regular Asterisk configuration files")
        before, info = path.read_bytes(), path.stat()
        if not re.search(rb"^\[ats-beta-callback-customer\]\s*$", before, re.MULTILINE):
            continue
        found = True
        after = callback.dialplan_bytes(before, callback.SOURCE.read_text().rstrip(), require_base=False)
        if before != after:
            pending.append((path, before, after, info))
    if not found:
        raise callback.InstallationError("Published customer callback context was not found")
    backups, written = [], []
    stamp = datetime.now(UTC).strftime(".before-ringback-%Y%m%dT%H%M%S%fZ.bak")
    try:
        for path, before, after, info in pending:
            backup = path.with_name(path.name + stamp)
            descriptor = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(before)
                stream.flush()
                os.fsync(stream.fileno())
            backups.append(backup)
            callback.atomic_write(path, after, info.st_uid, info.st_gid, info.st_mode & 0o777)
            written.append((path, before, info))
    except OSError:
        for path, before, info in reversed(written):
            callback.atomic_write(path, before, info.st_uid, info.st_gid, info.st_mode & 0o777)
        raise
    return backups


def main():
    if os.geteuid() != 0:
        raise SystemExit("Run as root using /opt/ats-beta/.venv/bin/python")
    try:
        state = subprocess.run(["asterisk", "-rx", "core show channels count"],
                               capture_output=True, text=True, timeout=10, check=True)
        if not re.search(r"^0 active channels\s*$", state.stdout, re.MULTILINE):
            raise callback.InstallationError("Finish active Asterisk calls before applying ringback")
        backups = install([Path("/etc/asterisk/extensions-ats-beta.conf"),
                           Path("/etc/asterisk/extensions-ats-beta-callback.conf")])
        for backup in backups:
            print(f"Private backup: {backup}")
        subprocess.run(["asterisk", "-rx", "dialplan reload"], check=True, capture_output=True, timeout=10)
        print("Ringback enabled before customer answer. Dialplan reloaded. No calls placed.")
    except callback.InstallationError as exc:
        raise SystemExit(f"Ringback preparation failed: {exc}") from None
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Ringback preparation failed ({type(exc).__name__}); private backups are retained") from None


if __name__ == "__main__":
    main()
