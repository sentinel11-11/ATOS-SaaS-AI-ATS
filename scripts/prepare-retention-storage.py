"""Allow the ATS worker to expire originals in dedicated ATS directories only."""

import grp
import os
import pwd
import subprocess
from pathlib import Path


def prepare(folder, owner, group):
    if not folder.exists():
        return False
    # Never change an unrelated target through a symlink, including a parent.
    if folder.resolve() != folder or not folder.is_dir():
        raise ValueError(f"Review dedicated ATS directory before enabling cleanup: {folder}")
    stat = folder.stat()
    if stat.st_uid != owner or stat.st_gid != group:
        raise ValueError(f"Unexpected owner/group on dedicated ATS directory: {folder}")
    folder.chmod(stat.st_mode | 0o2030)
    return True


def main():
    if os.geteuid() != 0:
        raise SystemExit("Run as root")
    pwd.getpwnam("ats-beta")
    try:
        account, group = pwd.getpwnam("asterisk"), grp.getgrnam("asterisk")
    except KeyError:
        return
    folder = Path("/var/spool/asterisk/monitor/ats-beta")
    if prepare(folder, account.pw_uid, group.gr_gid):
        subprocess.run(["usermod", "-a", "-G", "asterisk", "ats-beta"], check=True)
    # Existing media setup owns /var/lib/ats-beta-media; no ownership changes
    # are needed and custom roots remain the administrator's responsibility.


if __name__ == "__main__":
    main()
