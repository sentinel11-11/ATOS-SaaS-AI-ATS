#!/usr/bin/env bash
# Exercise the updater in a disposable container with real PostgreSQL and Unix permissions.
# Service management, Git, dependency installation and the HTTP probe use controlled stubs.
set -euo pipefail
adduser -D -h /var/lib/ats-beta ats-beta
export PGDATA=/tmp/recovery-postgres
mkdir -p "$PGDATA" /var/run/postgresql
chown postgres:postgres "$PGDATA" /var/run/postgresql
gosu postgres initdb -D "$PGDATA" --auth=trust >/tmp/initdb.log
gosu postgres pg_ctl -D "$PGDATA" -l /tmp/postgres.log -o '-c listen_addresses=' -w start
psql -U postgres -d postgres -v ON_ERROR_STOP=1 -c 'CREATE ROLE "ats-beta" LOGIN'
createdb -U postgres -O ats-beta ats_beta
psql -U ats-beta -d ats_beta -v ON_ERROR_STOP=1 -c 'CREATE TABLE call_attempts (status text)'
ln -s /usr/local/bin/psql /usr/bin/psql

mkdir -p /opt/ats-beta/.venv/bin /etc/ats-beta /var/lib/ats-beta
mkdir -p /opt/ats-beta/deploy/ubuntu /etc/systemd/system
cp /input/ats-beta-worker@.service /opt/ats-beta/deploy/ubuntu/
mkdir -p /opt/ats-beta-tools/installer/bin /opt/ats-beta-tools/node-v24.19.0-linux-x64/bin
printf '%s\n' 'ATS_DATABASE_URL=postgresql+psycopg://ats-beta@/ats_beta?host=/var/run/postgresql' >/etc/ats-beta/ats.env
cat >/usr/bin/runuser <<'SCRIPT'
#!/bin/sh
test "$1" = -u
user=$2
shift 3
exec /usr/local/bin/gosu "$user" "$@"
SCRIPT
cat >/usr/bin/git <<'SCRIPT'
#!/bin/sh
if [ "$1" = rev-parse ]; then printf '%040d\n' 1; fi
SCRIPT
cat >/usr/bin/systemctl <<'SCRIPT'
#!/bin/sh
printf 'systemctl %s\n' "$*" >>/tmp/update-events
if test "$*" = 'is-active --quiet ats-beta-webrtc-sync.timer' && test -f /tmp/timer-inactive; then exit 3; fi
SCRIPT
cat >/usr/bin/curl <<'SCRIPT'
#!/bin/sh
printf 'health probe\n' >>/tmp/update-events
SCRIPT
cat >/usr/bin/systemd-analyze <<'SCRIPT'
#!/bin/sh
test "$1" = verify
test -s "$2"
printf 'unit verified\n' >>/tmp/update-events
SCRIPT
cat >/opt/ats-beta/.venv/bin/python <<'SCRIPT'
#!/bin/sh
echo 'ModuleNotFoundError: No module named ats' >&2
exit 1
SCRIPT
cat >/opt/ats-beta-tools/installer/bin/uv <<'SCRIPT'
#!/bin/sh
set -eu
case " $* " in *' --reinstall-package atos-ats '*) ;; *) exit 10 ;; esac
rm -rf /opt/ats-beta/.venv/lib/python3.12/site-packages/cryptography/__pycache__
printf 'uv repaired\n' >>/tmp/update-events
cat >/opt/ats-beta/.venv/bin/python <<'PYTHON'
#!/bin/sh
if test "$1" = -m && test "$2" = alembic; then
  printf 'alembic upgrade\n' >>/tmp/update-events
elif test "$1" = scripts/prepare-retention-storage.py; then
  printf 'storage permissions prepared\n' >>/tmp/update-events
elif test "$1" = scripts/install-widget-webrtc.py && test "$2" = --install-auto-sync; then
  printf 'automatic browser provisioning checked\n' >>/tmp/update-events
  if test -f /tmp/webrtc-failure; then exit 17; fi
else
  exit 11
fi
PYTHON
SCRIPT
cat >/opt/ats-beta-tools/node-v24.19.0-linux-x64/bin/npm <<'SCRIPT'
#!/bin/sh
printf 'npm %s\n' "$*" >>/tmp/update-events
SCRIPT
chmod +x /usr/bin/runuser /usr/bin/git /usr/bin/systemctl /usr/bin/curl /usr/bin/systemd-analyze
chmod +x /opt/ats-beta/.venv/bin/python /opt/ats-beta-tools/installer/bin/uv /opt/ats-beta-tools/node-v24.19.0-linux-x64/bin/npm
chown -R ats-beta:ats-beta /opt/ats-beta
mkdir -p /opt/ats-beta/.venv/lib/python3.12/site-packages/cryptography/__pycache__
chmod 700 /opt/ats-beta/.venv/lib/python3.12/site-packages/cryptography/__pycache__
printf 'old bytecode\n' >/opt/ats-beta/.venv/lib/python3.12/site-packages/cryptography/__pycache__/module.pyc
touch /tmp/external-interpreter /tmp/update-events
chmod 666 /tmp/update-events
ln -s /tmp/external-interpreter /opt/ats-beta/.venv/bin/interpreter-link

# The failure is observable with the service user's actual filesystem permissions.
if gosu ats-beta rm -r /opt/ats-beta/.venv/lib/python3.12/site-packages/cryptography/__pycache__ 2>/dev/null; then
  echo 'Root-owned cache fixture did not reproduce the permission failure' >&2
  exit 1
fi
bash /input/update-beta.sh
test "$(stat -c %U /tmp/external-interpreter)" = root
grep -Fxq 'uv repaired' /tmp/update-events
grep -Fxq 'alembic upgrade' /tmp/update-events
grep -Fxq 'storage permissions prepared' /tmp/update-events
grep -Fxq 'automatic browser provisioning checked' /tmp/update-events
grep -Fxq 'unit verified' /tmp/update-events
grep -Fxq 'health probe' /tmp/update-events
test -s /var/lib/ats-beta/backups/*/ats_beta.dump

# A browser provisioning failure after a successful migration/health probe
# must not invoke the update failure trap or leave the primary units stopped.
touch /tmp/webrtc-failure
: >/tmp/update-events
if bash /input/update-beta.sh; then exit 1; fi
test "$(tail -n 2 /tmp/update-events | head -n 1)" = 'health probe'
test "$(tail -n 1 /tmp/update-events)" = 'automatic browser provisioning checked'
grep -Fxq 'systemctl start ats-beta-api ats-beta-worker@scheduler ats-beta-worker@telephony ats-beta-worker@inbox ats-beta-worker@crm' /tmp/update-events
rm /tmp/webrtc-failure

# Updating the application preserves an existing deliberately stopped timer.
touch /etc/systemd/system/ats-beta-webrtc-sync.timer /tmp/timer-inactive /tmp/webrtc-failure
: >/tmp/update-events
bash /input/update-beta.sh
grep -Fxq 'health probe' /tmp/update-events
if grep -Fq 'automatic browser provisioning checked' /tmp/update-events; then exit 1; fi
if grep -Fq 'systemctl start ats-beta-webrtc-sync' /tmp/update-events; then exit 1; fi
rm /tmp/timer-inactive /tmp/webrtc-failure

# An active call must stop the retry before installation and restore the scheduler.
psql -U ats-beta -d ats_beta -v ON_ERROR_STOP=1 -c "INSERT INTO call_attempts VALUES ('answered')"
: >/tmp/update-events
if bash /input/update-beta.sh; then exit 1; fi
test "$(wc -l </tmp/update-events)" = 3
grep -Fxq 'systemctl start ats-beta-worker@scheduler' /tmp/update-events

# Older schemas without inbound tables passed the successful updates above.
# Incoming calls and still-live return-call reservations must also block updates.
psql -U ats-beta -d ats_beta -v ON_ERROR_STOP=1 <<'SQL'
DELETE FROM call_attempts;
CREATE TABLE inbound_calls (status text);
CREATE TABLE inbound_callbacks (released_at timestamptz, expires_at timestamptz);
SQL
for inbound_state in ringing answered accepted connected; do
  psql -U ats-beta -d ats_beta -v ON_ERROR_STOP=1 -c "INSERT INTO inbound_calls VALUES ('$inbound_state')"
  : >/tmp/update-events
  if bash /input/update-beta.sh; then exit 1; fi
  test "$(wc -l </tmp/update-events)" = 3
  grep -Fxq 'systemctl start ats-beta-worker@scheduler' /tmp/update-events
  psql -U ats-beta -d ats_beta -v ON_ERROR_STOP=1 -c 'DELETE FROM inbound_calls'
done
psql -U ats-beta -d ats_beta -v ON_ERROR_STOP=1 -c "INSERT INTO inbound_callbacks VALUES (NULL, now()+interval '1 minute')"
: >/tmp/update-events
if bash /input/update-beta.sh; then exit 1; fi
test "$(wc -l </tmp/update-events)" = 3
psql -U ats-beta -d ats_beta -v ON_ERROR_STOP=1 -c 'DELETE FROM inbound_callbacks'

# Even if a call's AMI/DB event was missed, a live PBX channel stops the update.
cat >/usr/bin/asterisk <<'SCRIPT'
#!/bin/sh
if test -f /tmp/pbx-error; then exit 1; fi
if test -f /tmp/pbx-malformed; then echo 'Channel state unknown'; exit 0; fi
if test -f /tmp/pbx-active; then echo '1 active channels'; else echo '0 active channels'; fi
SCRIPT
chmod +x /usr/bin/asterisk
for pbx_state in active malformed error; do
  touch "/tmp/pbx-$pbx_state"
  : >/tmp/update-events
  if bash /input/update-beta.sh; then exit 1; fi
  grep -Fxq 'systemctl start ats-beta-worker@scheduler' /tmp/update-events
  if grep -Fq 'uv repaired' /tmp/update-events; then exit 1; fi
  if grep -Fq 'systemctl stop ats-beta-api' /tmp/update-events; then exit 1; fi
  rm "/tmp/pbx-$pbx_state"
done
bash /input/update-beta.sh

# A failed database query must also prevent installation.
psql -U ats-beta -d ats_beta -v ON_ERROR_STOP=1 -c 'DROP TABLE call_attempts'
: >/tmp/update-events
if bash /input/update-beta.sh; then exit 1; fi
test "$(wc -l </tmp/update-events)" = 3
grep -Fxq 'systemctl start ats-beta-worker@scheduler' /tmp/update-events
printf 'Update recovery, ownership, symlink preservation and database guards passed\n'
