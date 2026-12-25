"""Install the published optional AMD hooks without changing live-call or AMD settings."""

import argparse
import importlib.util
import os
import re
import stat
import subprocess
from datetime import UTC, datetime
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("callback_installer", Path(__file__).with_name("install-mobile-callback.py"))
callback = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(callback)

OLD_DIAL = " same => n,Dial(${ATS_TECH}/${ATS_MCM_DST}@${ATS_TRUNK},30)"
NEW_DIAL = (' same => n,Set(ATS_AMD_DIAL_OPTION=)\n'
            ' same => n,ExecIf($["${ATS_AMD_ENABLED}" = "1"]?Set(ATS_AMD_DIAL_OPTION=U(ats-beta-amd)))\n'
            ' same => n,Dial(${ATS_TECH}/${ATS_MCM_DST}@${ATS_TRUNK},30,${ATS_AMD_DIAL_OPTION})')
OLD_RECORD = ' same => n(media),MixMonitor(/var/spool/asterisk/monitor/ats-beta/${ATS_ATTEMPT_ID}.wav)'
NEW_RECORD = ' same => n(media),ExecIf($["${ATS_AMD_ENABLED}" != "1"]?MixMonitor(/var/spool/asterisk/monitor/ats-beta/${ATS_ATTEMPT_ID}.wav))'


def contents(original):
    value = callback.dialplan_bytes(original, callback.SOURCE.read_text().rstrip()).decode()
    answer = re.search(r"(?ms)^\[ats-beta-answer\]\s*\n(.*?)(?=^\[|\Z)", value)
    for line in (answer.group(1).splitlines() if answer else []):
        if "n(media)," in line and line.strip() not in {OLD_RECORD.strip(), NEW_RECORD.strip()}:
            raise callback.InstallationError("Standard media recording differs; review before adding a second recording writer")
    if NEW_DIAL not in value:
        if value.count(OLD_DIAL) != 1:
            raise callback.InstallationError("Standard outbound Dial differs from the published version; review before adding AMD")
        value = value.replace(OLD_DIAL, NEW_DIAL, 1)
    if OLD_RECORD in value:
        value = value.replace(OLD_RECORD, NEW_RECORD, 1)
    return value.encode()


def install(path):
    if path.is_symlink() or not path.is_file():
        raise callback.InstallationError("Select an existing regular beta dialplan")
    original, info = path.read_bytes(), path.stat()
    updated = contents(original)
    if original == updated:
        return None
    backup = path.with_name(path.name + datetime.now(UTC).strftime(".before-amd-%Y%m%dT%H%M%S%fZ.bak"))
    descriptor = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(original)
        stream.flush()
        os.fsync(stream.fileno())
    callback.atomic_write(path, updated, info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode))
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dialplan-file", type=Path, default=Path("/etc/asterisk/extensions-ats-beta.conf"))
    parser.add_argument("--check", action="store_true", help="Check dialplan compatibility and Asterisk without writing files")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Run as root using /opt/ats-beta/.venv/bin/python")
    try:
        if args.dialplan_file.is_symlink() or not args.dialplan_file.is_file():
            raise callback.InstallationError("Select an existing regular beta dialplan")
        original = args.dialplan_file.read_bytes()
        updated = contents(original)
        state = subprocess.run(["asterisk", "-rx", "core show channels count"], capture_output=True, text=True, timeout=10)
        count = re.search(r"^(\d+) active channels\s*$", state.stdout, re.M)
        if state.returncode or not count or count[1] != "0":
            raise callback.InstallationError("Stop dialing and finish calls before replacing AMD contexts")
        for app in ("AMD", "Originate", "ChanSpy", "MixMonitor", "StopMixMonitor", "TryExec", "Gosub", "UserEvent"):
            result = subprocess.run(["asterisk", "-rx", f"core show application {app}"],
                                    capture_output=True, text=True, timeout=10)
            if result.returncode or f"'{app}'" not in result.stdout or "[Syntax]" not in result.stdout:
                raise callback.InstallationError(f"Asterisk application {app} must be loaded")
        if args.check:
            print("Asterisk applications ready. No files changed.")
            print("Dialplan update required." if original != updated else "Dialplan file already current.")
            return
        callback.install_audio()
        backup = install(args.dialplan_file)
        print("AMD hooks installed. AMD remains controlled by the tenant setting; no calls were placed.")
        if backup:
            print(f"Private backup: {backup}")
        print("Update/restart ATOS API and workers before reloading this dialplan; see docs/ASTERISK_AMD_RU.md.")
    except callback.InstallationError as error:
        parser.exit(1, f"AMD installation failed: {error}\n")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"AMD installation failed ({type(error).__name__}). No settings were enabled.\n")


if __name__ == "__main__":
    main()
