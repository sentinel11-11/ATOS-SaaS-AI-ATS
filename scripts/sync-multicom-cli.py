"""Add missing caller-ID endpoints using an already configured Multicom trunk.

Standalone, standard-library repair: no application update, database writes,
registration changes or calls. Only use for numbers assigned to this SIP account.
"""

import argparse
import grp
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from uuid import UUID


class SyncError(Exception):
    pass


def command(args):
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise SyncError(f"Command failed: {Path(args[0]).name}")
    return result.stdout


def cli(action):
    output = command(["asterisk", "-rx", action])
    if "No such command '" in output:
        raise SyncError("Asterisk CLI command is not available: " + action)
    return output


def idle():
    match = re.search(r"^(\d+) active channels\s*$", cli("core show channels count"), re.M)
    if not match or int(match[1]):
        raise SyncError("Stop automatic dialing and finish calls before adding endpoints")


def endpoint(name):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        raise SyncError("Invalid endpoint name")
    output = cli("pjsip show endpoint " + name)
    if "Unable to find object " + name in output:
        return None
    values = dict(re.findall(r"^[ \t]*([a-z0-9_]+)[ \t]*:[ \t]*(.*?)[ \t]*$", output, re.M))
    if "aors" not in values:
        raise SyncError("Cannot inspect PJSIP endpoint: " + name)
    return values


def numbers_for_call(call_id):
    # Scope the pool to the actual attempt's tenant, including on legacy servers
    # that have more than one tenant. No encrypted connection data is needed.
    sql = f"""SELECT DISTINCT n.phone FROM caller_numbers n
JOIN call_attempts a ON a.tenant_id=n.tenant_id
WHERE a.id='{call_id}' AND a.route='multicom_ami'
AND n.provider='multicom_ami' AND n.enabled AND n.verified
AND n.enabled_outgoing AND NOT n.quarantined ORDER BY n.phone"""
    return command(["runuser", "-u", "ats-beta", "--", "psql", "-X", "-h", "/var/run/postgresql",
                    "-d", "ats_beta", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-c", sql]).splitlines()


def checked_numbers(values):
    result = list(dict.fromkeys(value.strip() for value in values if value.strip()))
    if not result or len(result) > 100 or any(not re.fullmatch(r"[0-9]{10}", value) for value in result):
        raise SyncError("Expected 1 to 100 approved ten-digit caller numbers")
    return result


def render(numbers, reference):
    for key in ("transport", "aors", "from_domain"):
        if not re.fullmatch(r"[A-Za-z0-9_.:,\[\]-]+", reference.get(key, "")):
            raise SyncError("Missing or unsupported trunk setting: " + key)
    auth = reference.get("outbound_auth", "")
    if auth and not re.fullmatch(r"[A-Za-z0-9_.,-]+", auth):
        raise SyncError("Unsupported trunk authentication reference")
    codecs = reference.get("allow", "").strip("()").replace("|", ",")
    if not re.fullmatch(r"[A-Za-z0-9_,]+", codecs):
        raise SyncError("Missing or unsupported trunk codecs")
    common = ["type=endpoint", "identify_by=ip", "context=ats-phone-deny",
              *(f"{key}={reference[key]}" for key in ("transport", "aors", "from_domain")),
              "disallow=all", "allow=" + codecs]
    if auth:
        common.append("outbound_auth=" + auth)
    for key in ("direct_media", "rtp_symmetric", "force_rport", "rewrite_contact"):
        value = reference.get(key, "")
        if value in {"yes", "no"}:
            common.append(key + "=" + value)
    return "; Added by ATOS sync-multicom-cli.py; existing endpoints are preserved.\n" + "\n\n".join(
        "\n".join([f"[mcm-cli-{number}]", *common, "from_user=" + number, f'callerid="ATOS" <{number}>'])
        for number in numbers
    ) + "\n"


def replace_config(path, contents, metadata):
    descriptor, temporary = tempfile.mkstemp(prefix=".ats-pjsip-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            os.fchown(output.fileno(), metadata.st_uid, metadata.st_gid)
            os.fchmod(output.fileno(), metadata.st_mode & 0o777)
            output.write(contents)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def sync(numbers, reference_name, directory, backup_parent):
    idle()
    reference = endpoint(reference_name)
    if reference is None:
        raise SyncError("Reference SIP trunk does not exist")
    missing = []
    for number in checked_numbers(numbers):
        current = endpoint("mcm-cli-" + number)
        if current is None:
            missing.append(number)
        elif current.get("from_user") != number:
            raise SyncError("Existing endpoint has another Caller ID; left untouched: " + number)
    if not missing:
        print("All approved pool endpoints are already loaded; no files or services changed.")
        return
    generated = render(missing, reference).encode()
    main = (directory / "pjsip.conf").resolve(strict=True)
    original, metadata = main.read_bytes(), main.stat()
    group = grp.getgrnam("asterisk").gr_gid
    backup = Path(tempfile.mkdtemp(prefix="ats-mcm-cli-backup-", dir=backup_parent))
    (backup / "pjsip.conf").write_bytes(original)
    (backup / "pjsip.conf").chmod(0o600)
    print("Private configuration backup: " + str(backup / "pjsip.conf"))
    descriptor, filename = tempfile.mkstemp(prefix="pjsip-ats-pool-", suffix=".conf", dir=directory)
    extra = Path(filename)
    applied = False
    try:
        with os.fdopen(descriptor, "wb") as output:
            os.fchown(output.fileno(), 0, group)
            os.fchmod(output.fileno(), 0o640)
            output.write(generated)
        idle()  # Recheck after the read-only pool and endpoint inspection.
        replace_config(main, original + f'\n#include "{extra.name}"\n'.encode(), metadata)
        applied = True
        cli("module reload res_pjsip.so")
        for number in missing:
            deadline = time.monotonic() + 5
            while True:
                loaded = endpoint("mcm-cli-" + number)
                if loaded is not None and loaded.get("from_user") == number and loaded.get("aors") == reference["aors"]:
                    break
                if time.monotonic() >= deadline:
                    raise SyncError("New endpoint did not load: " + number)
                time.sleep(.1)
    except Exception:
        if applied:
            replace_config(main, original, metadata)
        extra.unlink(missing_ok=True)
        if applied:
            cli("module reload res_pjsip.so")
        raise
    print("Added pool endpoints: " + ", ".join(missing))
    print("Preserved existing endpoints and SIP account. No calls or service restarts.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--call-id", type=UUID)
    source.add_argument("--numbers-file", type=Path, help="Approved ten-digit numbers, one per line")
    parser.add_argument("--reference", default="mcm")
    parser.add_argument("--asterisk-dir", type=Path, default=Path("/etc/asterisk"))
    parser.add_argument("--backup-parent", type=Path, default=Path("/root"))
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Run as root")
    try:
        numbers = numbers_for_call(args.call_id) if args.call_id else args.numbers_file.read_text().splitlines()
        sync(numbers, args.reference, args.asterisk_dir, args.backup_parent)
    except (OSError, KeyError, SyncError) as error:
        parser.exit(1, f"Pool endpoint preparation failed: {error}\n")


if __name__ == "__main__":
    main()
