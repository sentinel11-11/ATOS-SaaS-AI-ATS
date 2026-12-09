"""Switch the generated nine-number SPK Multicom trunk to TCP on an idle PBX.

Run as root: python3 /opt/ats-beta/scripts/spkats-switch-tcp.py
Creates a backup under /root and restarts Asterisk. Operator endpoints retain UDP.
"""

import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path


def convert(source):
    if "[transport-mcm-tcp]" in source:
        raise ValueError("TCP transport already exists; inspect the current configuration")
    parts = re.split(r"(?m)(?=^\[)", source)
    tcp = None
    changed = 0
    aors = 0
    for index, block in enumerate(parts):
        header = re.match(r"\[([^\]]+)\]", block)
        name = header.group(1) if header else ""
        if name == "transport-udp":
            if tcp is not None or block.count("protocol=udp\n") != 1:
                raise ValueError("Unexpected UDP transport")
            tcp = block.replace("[transport-udp]", "[transport-mcm-tcp]", 1).replace(
                "protocol=udp\n", "protocol=tcp\n", 1
            )
        if name in {"mcm", "mcm-registration"} or re.fullmatch(r"mcm-cli-[0-9]{10}", name):
            block, count = re.subn(
                r"(?m)^transport=transport-udp$", "transport=transport-mcm-tcp", block
            )
            if count != 1:
                raise ValueError("Unexpected trunk transport")
            changed += 1
        field = (
            "server_uri" if name == "mcm-registration" else "contact" if name == "mcm-aor" else None
        )
        if field:
            block, count = re.subn(
                r"(?m)^" + field + r"=(sip:[^\r\n;\\]+)$",
                lambda match, field=field: field + "=" + match.group(1) + r"\;transport=tcp",
                block,
            )
            if count != 1:
                raise ValueError("Unexpected trunk URI")
            aors += 1
        parts[index] = block
    if tcp is None or changed != 11 or aors != 2:
        raise ValueError(
            "Expected the generated SPK configuration: nine caller IDs and one registration"
        )
    return "".join(parts).rstrip() + "\n\n" + tcp.rstrip() + "\n"


def main():
    if os.geteuid() != 0:
        raise SystemExit("Run as root")
    path = Path("/etc/asterisk/pjsip-ats-customer.conf")
    if path.is_symlink() or not path.is_file():
        raise SystemExit("Expected a regular customer configuration")
    info = path.stat()
    source = path.read_text()
    try:
        updated = convert(source)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    channels = subprocess.check_output(["asterisk", "-rx", "core show channels count"], text=True)
    if not re.search(r"(?m)^0 active channels\s*$", channels):
        raise SystemExit("Active or unverified channels: configuration was not changed")
    backup = Path("/root/pjsip-ats-customer.before-tcp-" + str(time.time_ns()) + ".conf")
    shutil.copy2(path, backup)
    temporary = path.with_name(path.name + ".tcp.new")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
        os.chown(temporary, info.st_uid, info.st_gid)
        os.chmod(temporary, stat.S_IMODE(info.st_mode))
        if path.read_text() != source:
            raise SystemExit("Configuration changed concurrently; installation stopped")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    print("Backup:", backup, flush=True)
    subprocess.run(["systemctl", "restart", "asterisk"], check=True)
    print("TCP configured. Check registration in 30 seconds.")


if __name__ == "__main__":
    main()
