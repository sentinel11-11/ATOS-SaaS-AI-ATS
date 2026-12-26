#!/bin/bash
# Apply only the code-only inbound hotfix to the 0022 / AMD2 release.
# Run a pinned copy outside the checkout: bash SCRIPT HOST REVISION [--apply]
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
umask 077
old=de5dee989e7d68aff029952803ee9a232c4f1ebc
target=${2:-}
scheduler=ats-beta-worker@scheduler
phone=ats-beta-worker@telephony
return_service=ats-beta-return-call.service
dial=/etc/asterisk/extensions-ats-beta-return-call.conf
fail() { printf 'STOP %s\n' "$*" >&2; exit 1; }
as_ats() { runuser -u ats-beta -- "$@"; }
repo() { as_ats git "$@"; }
idle() {
    local state reservations
    state=$(asterisk -rx 'core show channels count') || return 1
    grep -Eq '^0 active channels[[:space:]]*$' <<<"$state" || return 1
    reservations=$(as_ats psql -X -w -h /var/run/postgresql -d ats_beta -Atq -v ON_ERROR_STOP=1 -c "
      SET statement_timeout='5s';
      SELECT (SELECT count(*) FROM call_attempts WHERE status IN ('prepared','dispatching','accepted','answered','unknown')) +
        (SELECT count(*) FROM inbound_calls WHERE status IN ('ringing','accepted','answered','connected')) +
        (SELECT count(*) FROM inbound_callbacks WHERE released_at IS NULL AND expires_at>now())") || return 1
    [[ "$reservations" == 0 ]]
}
connected() {
    local invocation
    invocation=$(systemctl show "$phone" -p InvocationID --value) || return 1
    [[ -n "$invocation" ]] && systemctl is-active --quiet "$phone" &&
      journalctl --no-pager -o cat "_SYSTEMD_INVOCATION_ID=$invocation" | grep -F 'ami_listener_connected inbound=True' >/dev/null &&
      asterisk -rx 'manager show connected' | grep -Eq '^[[:space:]]*[1-9][0-9]* users? connected'
}
[[ "$(id -u)" == 0 && "$(hostname -s)" == "${1:-}" && "$target" =~ ^[0-9a-f]{40}$ ]] || fail 'Check host and revision'
[[ $# == 2 || ( $# == 3 && "$3" == --apply ) ]] || fail 'Check arguments'
cd /opt/ats-beta
exec 9>/run/lock/ats-beta-inbound.lock
flock -n 9 || fail 'Another update is running'
[[ "$(repo branch --show-current)" == main && "$(repo rev-parse HEAD)" == "$old" ]] || fail 'Unexpected local version'
[[ "$(repo rev-parse "$target^")" == "$old" ]] || fail 'Expected direct hotfix'
changes=$(repo status --porcelain)
[[ -z "$changes" ]] || fail 'Local changes'
repo diff --quiet "$old" "$target" -- migrations pyproject.toml uv.lock frontend || fail 'Requires full updater'
grep -Fxq 'ATS_DATABASE_URL=postgresql+psycopg://ats-beta@/ats_beta?host=/var/run/postgresql' /etc/ats-beta/ats.env || fail 'Custom database'
as_ats .venv/bin/python -IB -c 'from pathlib import Path; import ats; assert Path(ats.__file__).resolve().parent == Path("/opt/ats-beta/src/ats")'
for service in asterisk "$phone" "$scheduler" ats-beta-return-call.socket ats-beta-api; do
    systemctl is-active --quiet "$service" || fail "Inactive $service"
done
idle || fail 'Active channels or unresolved calls/reservations'
agi_dir=$(asterisk -rx 'core show settings' | awk -F: '/AGI Scripts directory/ {gsub(/^[ \t]+|[ \t]+$/, "", $2); print $2; exit}')
agi=$agi_dir/ats_return_call.py
[[ "$agi_dir" == /* && -f "$agi" && ! -L "$agi" && -f "$dial" && ! -L "$dial" ]] || fail 'Review AGI or dialplan path'
cmp -s "$agi" deploy/asterisk/agi/ats_return_call.py || fail 'Local AGI differs'
cmp -s "$dial" tests/fixtures/return-call-v1.conf || cmp -s "$dial" deploy/asterisk/extensions-ats-beta-return-call.conf || fail 'Local dialplan differs'
for file in ats-beta-return-call.socket ats-beta-return-call.service; do
    cmp -s /etc/systemd/system/"$file" deploy/ubuntu/"$file" || fail "Custom unit $file"
done
printf 'CHECKED %s, no calls, managed AGI and dialplan\n' "$(hostname -s)"
[[ "${3:-}" == --apply ]] || exit 0
backup=$(mktemp -d /root/ats-inbound.XXXXXXXX)
cp -a "$agi" "$dial" "$backup/"
printf '%s\n' "$old" > "$backup/revision"
printf 'Backup %s\n' "$backup"
changed=0
recover() {
    local rc=$?
    trap - EXIT INT TERM
    set +e
    if (( rc != 0 )); then
        if (( changed )); then
            if idle; then
                printf 'Restoring previous release from %s\n' "$backup"
                repo switch main &&
                  cp -a "$backup/ats_return_call.py" "$agi" &&
                  cp -a "$backup/extensions-ats-beta-return-call.conf" "$dial" &&
                  systemctl restart "$return_service" "$phone" &&
                  asterisk -rx 'dialplan reload' || echo 'CHECK RECOVERY'
            else
                echo 'Manual review required. Calls or reservations detected. No rollback during calls.'
            fi
        fi
        systemctl start "$scheduler"
        repo status -sb
        systemctl is-active "$phone" "$scheduler" "$return_service"
    fi
    exit "$rc"
}
trap recover EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
systemctl stop "$scheduler"
idle || fail 'A call started during preparation'
repo switch --no-overwrite-ignore --detach "$target"
changed=1
as_ats .venv/bin/python -IB -c 'import ats.workers, ats.inbound_reconciliation, ats.return_call_agi'
idle || fail 'Call detected before telephony restart'
systemctl restart "$phone"
for i in {1..20}; do
    if connected; then break; fi
    sleep 1
done
connected || fail 'AMI login could not be verified'
idle || fail 'Call detected before return route upgrade'
bash deploy/ubuntu/install-return-call.sh --update
asterisk -rx 'dialplan show ats-beta-return-call-end' | grep -F 'ANSWEREDTIME' >/dev/null || fail 'Missing terminal handler'
systemctl is-active --quiet "$return_service"
connected || fail 'AMI listener disconnected'
curl -fsS --max-time 5 http://127.0.0.1:9130/health/ready
printf '\n'
repo fetch --no-tags . "$target:refs/heads/main"
changed=0
repo switch --no-overwrite-ignore main
systemctl start "$scheduler"
systemctl is-active --quiet "$scheduler"
trap - EXIT INT TERM
repo status -sb
asterisk -rx 'manager show connected' | tail -1
printf 'INBOUND FIX READY %s, AMI connected, scheduler active\n' "$(repo rev-parse --short HEAD)"
