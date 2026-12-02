"""Read-only private export of Asterisk, related service settings and an optional ATS dump."""

import argparse
import hashlib
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

CONFIG_PATHS = (
    "/etc/asterisk",
    "/etc/default/asterisk",
    "/etc/logrotate.d/asterisk",
    "/etc/systemd/system/asterisk.service",
    "/etc/systemd/system/asterisk.service.d",
    "/lib/systemd/system/asterisk.service",
    "/usr/lib/systemd/system/asterisk.service",
    "/etc/systemd/system/ats-beta-api.service",
    "/etc/systemd/system/ats-beta-worker@.service",
    "/etc/systemd/system/ats-beta-worker@.service.d",
    "/etc/systemd/system/ats-beta-worker@scheduler.service.d",
    "/etc/systemd/system/ats-beta-worker@telephony.service.d",
    "/etc/systemd/system/ats-beta-return-call.service",
    "/etc/systemd/system/ats-beta-return-call.socket",
    "/etc/ats-beta",
    "/etc/nginx",
    "/etc/letsencrypt",
    "/etc/ufw",
    "/etc/fail2ban",
    "/etc/nftables.conf",
    "/etc/iptables",
    "/usr/share/asterisk/agi-bin",
    "/var/lib/asterisk/agi-bin",
    "/var/lib/ats-beta-media",
)
FULL_PATHS = (
    "/var/lib/asterisk", "/var/spool/asterisk", "/var/log/asterisk", "/usr/lib/asterisk",
    "/usr/lib/x86_64-linux-gnu/asterisk", "/usr/share/asterisk", "/usr/sbin/asterisk",
)
COMMANDS = {
    "asterisk-version": ["asterisk", "-rx", "core show version"],
    "asterisk-settings": ["asterisk", "-rx", "core show settings"],
    "asterisk-channels": ["asterisk", "-rx", "core show channels count"],
    "asterisk-modules": ["asterisk", "-rx", "module show"],
    "pjsip-endpoints": ["asterisk", "-rx", "pjsip show endpoints"],
    "pjsip-registrations": ["asterisk", "-rx", "pjsip show registrations"],
    "pjsip-transports": ["asterisk", "-rx", "pjsip show transports"],
    "dialplan": ["asterisk", "-rx", "dialplan show"],
    "http": ["asterisk", "-rx", "http show status"],
    "packages": ["dpkg-query", "-W"],
    "asterisk-unit": ["systemctl", "cat", "asterisk.service"],
    "interfaces": ["ip", "address", "show"],
    "routes": ["ip", "route", "show"],
    "listeners": ["ss", "-lntup"],
    "firewall": ["nft", "list", "ruleset"],
    "source-revision": ["git", "-C", "/opt/ats-beta", "rev-parse", "HEAD"],
    "os-release": ["cat", "/etc/os-release"],
}


def add_bytes(archive, name, data, mode=0o600):
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime = len(data), mode, int(datetime.now(UTC).timestamp())
    archive.addfile(info, io.BytesIO(data))


def sqlite_snapshot(path, destination):
    with path.open("rb") as source:
        if source.read(16) != b"SQLite format 3\0":
            return False
    # Online SQLite backup reads a consistent database without stopping Asterisk.
    deadline = time.monotonic() + 30

    def progress(_status, _remaining, _total):
        if time.monotonic() > deadline:
            raise TimeoutError("SQLite backup timed out")

    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10) as source:
        with sqlite3.connect(destination) as target:
            source.backup(target, pages=1024, progress=progress, sleep=0.05)
    os.chmod(destination, 0o600)
    return True


def add_tree(archive, path, temporary, report, seen):
    relative = str(path).lstrip("/")
    if relative in seen:
        return
    seen.add(relative)
    try:
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            archive.add(path, arcname="files/" + relative, recursive=False)
            for child in sorted(path.iterdir()):
                add_tree(archive, child, temporary, report, seen)
        elif stat.S_ISLNK(info.st_mode):
            # Preserve the link as a link. Never pull unrelated data through it.
            archive.add(path, arcname="files/" + relative, recursive=False)
        elif stat.S_ISREG(info.st_mode):
            if any(
                str(path) == database + suffix
                for database in report["sqlite_snapshots"]
                for suffix in ("-wal", "-shm", "-journal")
            ):
                report["skipped_sqlite_sidecars"].append(str(path))
                return
            snapshot = temporary / hashlib.sha256(str(path).encode()).hexdigest()
            if path.name.endswith((".sqlite3", ".sqlite", ".db")):
                if sqlite_snapshot(path, snapshot):
                    member = archive.gettarinfo(path, arcname="files/" + relative)
                    member.size = snapshot.stat().st_size
                    with snapshot.open("rb") as source:
                        archive.addfile(member, source)
                    report["sqlite_snapshots"].append(str(path))
                    snapshot.unlink()
                    return
            # Live logs/recordings can change while exporting. A private,
            # single-file staging copy keeps the tar stream valid if they do.
            member = archive.gettarinfo(path, arcname="files/" + relative)
            shutil.copyfile(path, snapshot, follow_symlinks=False)
            if snapshot.is_symlink():
                snapshot.unlink()
                raise OSError("Source changed to a symbolic link")
            member.size = snapshot.stat().st_size
            with snapshot.open("rb") as source:
                archive.addfile(member, source)
            snapshot.unlink()
        else:
            report["skipped_special_files"].append(str(path))
    except (OSError, sqlite3.Error) as exc:
        report["errors"].append({"path": str(path), "type": type(exc).__name__})


def capture(command):
    try:
        result = subprocess.run(command, capture_output=True, timeout=30, check=False)
        return result.stdout + result.stderr, result.returncode
    except (OSError, subprocess.TimeoutExpired) as exc:
        return (type(exc).__name__ + "\n").encode(), None


def export(output, full=False, include_app=False, paths=None, commands=None):
    roots = (
        list(paths)
        if paths is not None
        else [Path(value) for value in CONFIG_PATHS + (FULL_PATHS if full else ())]
    )
    if include_app:
        roots.append(Path("/var/lib/ats-beta/recordings"))
    # Prevent an archive from recursively including itself or another output.
    target = output.resolve()
    if any(target.is_relative_to(path.resolve()) for path in roots if path.is_dir()):
        raise ValueError("Place the export outside the captured directories")
    descriptor = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    report = {
        "created_utc": datetime.now(UTC).isoformat(),
        "full": full,
        "include_app": include_app,
        "sqlite_snapshots": [],
        "skipped_sqlite_sidecars": [],
        "skipped_special_files": [],
        "missing_paths": [],
        "errors": [],
        "commands": {},
    }
    try:
        with (
            tempfile.TemporaryDirectory(prefix="ats-export-") as temporary_name,
            os.fdopen(descriptor, "wb") as stream,
        ):
            temporary = Path(temporary_name)
            with tarfile.open(fileobj=stream, mode="w:gz", dereference=False) as archive:
                seen = set()
                for path in roots:
                    if path.exists() or path.is_symlink():
                        add_tree(archive, path, temporary, report, seen)
                    else:
                        report["missing_paths"].append(str(path))
                for name, command in (COMMANDS if commands is None else commands).items():
                    data, code = capture(command)
                    add_bytes(archive, f"diagnostics/{name}.txt", data)
                    report["commands"][name] = {"exit_code": code}
                if include_app:
                    dump = temporary / "ats_beta.dump"
                    with dump.open("wb") as destination:
                        result = subprocess.run(
                            [
                                "runuser",
                                "-u",
                                "ats-beta",
                                "--",
                                "pg_dump",
                                "--host=/var/run/postgresql",
                                "--dbname=ats_beta",
                                "--format=custom",
                            ],
                            stdout=destination,
                            stderr=subprocess.PIPE,
                            timeout=300,
                            check=False,
                        )
                    if result.returncode:
                        report["errors"].append({"path": "ats_beta.dump", "type": "pg_dump_failed"})
                    else:
                        archive.add(dump, arcname="application/ats_beta.dump")
                add_bytes(
                    archive,
                    "manifest.json",
                    (json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode(),
                )
                add_bytes(
                    archive,
                    "README.txt",
                    (
                        "Private backup: contains SIP/AMI passwords and possibly TLS keys, personal data and audio.\n"
                        "Inspect manifest.json for missing paths, failed captures and SQLite snapshots.\n"
                        "Do not blindly extract over another server: UIDs, IPs, domains, paths and certificates differ.\n"
                        "Use the per-customer profile for a new client; this archive preserves the current installation.\n"
                    ).encode(),
                )
        with output.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        check_path = output.with_name(output.name + ".sha256")
        with os.fdopen(
            os.open(check_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
        ) as check:
            check.write(f"{digest}  {output.name}\n")
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("/root/asterisk-export.tar.gz"))
    parser.add_argument(
        "--full",
        action="store_true",
        help="Include all Asterisk data, recordings, logs and modules",
    )
    parser.add_argument(
        "--include-app",
        action="store_true",
        help="Also include ATS recordings and a local ats_beta PostgreSQL dump",
    )
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Run as root; the export contains private configuration")
    if not shutil.which("asterisk"):
        parser.error("Run this command on the Asterisk VPS")
    try:
        report = export(args.output, args.full, args.include_app)
    except Exception as exc:
        raise SystemExit(
            f"Asterisk export failed ({type(exc).__name__}). Existing output files are not overwritten."
        ) from None
    print(
        f"Private archive: {args.output}\nChecksum: {args.output}.sha256\nSize: {args.output.stat().st_size} bytes"
    )
    if report["errors"]:
        raise SystemExit(
            "Some files could not be exported; inspect manifest.json inside the private archive"
        )


if __name__ == "__main__":
    main()
