#!/bin/bash
# Single-host, code-only pilot from the checked 0022 release. Run from a pinned
# copy outside the checkout. The default performs checks without switching code.
set -Eeuo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
umask 077
app=/opt/ats-beta
old=ccdc3f416131e8dac3d72fca1e3cf9ada66cb4c7
candidate=e34463d0463d45ae0d405ea4977758b5f349c0f3
dial=/etc/asterisk/extensions-ats-beta.conf
spool=/var/spool/asterisk/monitor/ats-beta/amd2
unit=/etc/systemd/system/ats-beta-amd2.service
rule=/etc/tmpfiles.d/ats-beta-amd2.conf
scheduler=ats-beta-worker@scheduler
workers=(ats-beta-api ats-beta-worker@telephony ats-beta-worker@inbox ats-beta-worker@crm)
fail() { printf 'STOP %s\n' "$*" >&2; exit 1; }
as_ats() { runuser -u ats-beta -- "$@"; }
repo() { as_ats git -C "$app" "$@"; }
sql() { as_ats psql -X -w -h /var/run/postgresql -d ats_beta -v ON_ERROR_STOP=1 -Atqc "SET statement_timeout='5s'; $1"; }
idle() {
    local state reservations
    state=$(asterisk -n -rx 'core show channels count') || return 1
    grep -Eq '^0 active channels[[:space:]]*$' <<<"$state" || return 1
    reservations=$(sql "SELECT
      (SELECT count(*) FROM call_attempts WHERE status IN ('prepared','dispatching','accepted','answered','unknown')) +
      (SELECT count(*) FROM inbound_calls WHERE status IN ('ringing','accepted','answered','connected')) +
      (SELECT count(*) FROM inbound_callbacks WHERE released_at IS NULL AND expires_at>now())") || return 1
    [[ "$reservations" == 0 ]]
}
ready() {
    local i
    for i in {1..20}; do
        if curl -fs --max-time 2 http://127.0.0.1:9130/health/ready |
              grep -Eq '"status"[[:space:]]*:[[:space:]]*"ready"'; then return 0; fi
        sleep 1
    done
    return 1
}
verify_main() {
    [[ "$(repo branch --show-current)" == main && "$(repo rev-parse HEAD)" == "$old" ]] || fail 'Unexpected source revision'
    local changes
    changes=$(repo status --porcelain)
    [[ -z "$changes" ]] || fail 'Preserve local changes before updating'
}
[[ "$(id -u)" == 0 && "$#" -ge 2 && "$#" -le 3 ]] || fail 'Usage: pilot-amd2.sh HOST STAGE [--apply]'
[[ "$1" == "$(hostname -s)" ]] || fail 'Wrong VPS'
stage=$2
[[ "$stage" =~ ^/var/lib/ats-beta/amd2-stage\.[a-zA-Z0-9]{8}$ && "$(realpath -e "$stage")" == "$stage" ]] || fail 'Unexpected stage'
[[ -z "${3:-}" || "${3:-}" == --apply ]] || fail 'Unexpected option'
cd "$app"
exec 9>/run/lock/ats-beta-amd2.lock
flock -n 9 || fail 'Pilot already in progress'
verify_main
repo cat-file -e "$candidate^{commit}"
repo diff --quiet "$old" "$candidate" -- migrations pyproject.toml uv.lock frontend/package.json frontend/package-lock.json || fail 'Use the full updater for dependency or schema changes'
[[ "$(sql 'SELECT version_num FROM alembic_version')" == 0022 ]] || fail 'Unexpected database revision'
grep -Fxq 'ATS_DATABASE_URL=postgresql+psycopg://ats-beta@/ats_beta?host=/var/run/postgresql' /etc/ats-beta/ats.env || fail 'Non-standard database'
[[ -s frontend/dist/index.html && -s "$stage/frontend/dist/index.html" && -s "$stage/frontend/dist/assets/index-DMHknXjz.js" ]] || fail 'Missing frontend build'
for path in frontend/dist "$stage/frontend/dist" "$dial" "$spool"; do
    [[ "$(realpath -m "$path")" == "$(realpath -ms "$path")" ]] || fail 'Review symlinks before switching'
done
[[ "$(stat -c %d frontend/dist)" == "$(stat -c %d "$stage/frontend/dist")" ]] || fail 'Staging must share the frontend filesystem'
for path in "$unit" "$rule" "$spool" "$stage/previous-dist"; do
    [[ ! -e "$path" && ! -L "$path" ]] || fail "Already exists, preserve $path"
done
for service in asterisk "$scheduler" "${workers[@]}" systemd-tmpfiles-clean.timer; do
    systemctl is-active --quiet "$service" || fail "Inactive $service"
done
ready || fail 'Current API not ready'
idle || fail 'Active channels or unresolved reservations'
as_ats .venv/bin/python -IB -c 'from pathlib import Path; import ats; assert Path(ats.__file__).resolve().parent == Path("/opt/ats-beta/src/ats")'
for file in scripts/install-amd.py scripts/install-mobile-callback.py deploy/asterisk/extensions-ats-beta-callback.conf; do
    repo show "$candidate:$file" | cmp - "$stage/$file" || fail 'Staging revision mismatch'
done
.venv/bin/python -IB "$stage/scripts/install-amd.py" --check
grep -Fxq '; ATOS_CALLBACK_VERSION=7' "$dial" || fail 'Expected V7'
printf 'CHECKED %s, no active calls or reservations, schema 0022\n' "$(hostname -s)"
[[ "${3:-}" == --apply ]] || exit 0

backup=$(mktemp -d /root/ats-amd2-backup.XXXXXXXX)
printf 'Private backup %s\n' "$backup"
printf '%s\n' "$old" >"$backup/revision"
cp -a "$dial" "$backup/dialplan"
cp -a /etc/ats-beta/ats.env "$backup/env"
as_ats pg_dump -w -h /var/run/postgresql -Fc ats_beta >"$backup/ats_beta.dump"
pg_restore --list "$backup/ats_beta.dump" >/dev/null
# Keep the old bundle for tabs that loaded the previous index before cutover.
for asset in frontend/dist/assets/*; do
    if [[ -f "$asset" && ! -e "$stage/frontend/dist/assets/${asset##*/}" ]]; then
        as_ats cp -p "$asset" "$stage/frontend/dist/assets/"
    fi
done
repo show "$candidate:deploy/ubuntu/ats-beta-amd2.service" >"$backup/ats-beta-amd2.service"
repo show "$candidate:deploy/ubuntu/ats-beta-amd2-tmpfiles.conf" >"$backup/tmpfiles.conf"
systemd-analyze verify "$backup/ats-beta-amd2.service"
verify_main
idle || fail 'A call started during preparation'

paused=0 stopped=0 switched=0 changed=0 extra=0
recover() {
    local rc=$?
    trap - EXIT INT TERM
    set +e
    if (( rc != 0 )); then
        printf 'Pilot interrupted. Backup %s\n' "$backup" >&2
        if (( stopped )); then
            if (( switched )) && idle; then
                systemctl stop "${workers[@]}"
                repo switch main || printf 'CHECK GIT REVISION\n' >&2
                if [[ -d "$stage/previous-dist" ]]; then
                    if [[ -d frontend/dist ]]; then as_ats mv -T frontend/dist "$stage/failed-dist"; fi
                    as_ats mv -T "$stage/previous-dist" frontend/dist
                fi
            fi
            systemctl start "${workers[@]}"
        fi
        if (( extra )); then systemctl disable --now ats-beta-amd2.service; fi
        if (( changed )) && idle; then
            cp -a "$backup/dialplan" "$dial.amd2-restore-$$" &&
              mv -T "$dial.amd2-restore-$$" "$dial" &&
              asterisk -rx 'dialplan reload'
        fi
        if (( paused )); then systemctl start "$scheduler"; fi
        printf 'Current revision %s\n' "$(repo rev-parse --short HEAD)"
        systemctl is-active "$scheduler" "${workers[@]}"
        ready && echo 'API ready' || echo 'CHECK API'
    fi
    exit "$rc"
}
trap recover EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
paused=1
systemctl stop "$scheduler"
idle || fail 'Call detected before switch'
.venv/bin/python -IB "$stage/scripts/install-amd.py"
changed=1
idle || fail 'Call detected before dialplan reload'
asterisk -rx 'dialplan reload'
asterisk -rx 'dialplan show ats-beta-amd' | grep -F ATS_AMD2 >/dev/null
install -m 0644 "$backup/tmpfiles.conf" "$rule"
systemd-tmpfiles --create ats-beta-amd2.conf
install -m 0644 "$backup/ats-beta-amd2.service" "$unit"
systemctl daemon-reload
idle || fail 'Call detected before application restart'
stopped=1
systemctl stop "${workers[@]}"
idle || fail 'Call detected while stopping workers'
repo switch --no-track -c pilot-amd2 "$candidate"
switched=1
as_ats mv -T frontend/dist "$stage/previous-dist"
as_ats mv -T "$stage/frontend/dist" frontend/dist
systemctl start "${workers[@]}"
ready || fail 'Updated API not ready'
for service in "${workers[@]}"; do systemctl is-active --quiet "$service"; done
stopped=0
systemctl start "$scheduler"
paused=0
systemctl is-active --quiet "$scheduler"
# The collector is independent. A failed readiness probe must not interrupt
# a healthy API, scheduler or a conversation that may already have started.
changed=0
extra=1
systemctl enable --now ats-beta-amd2.service
for i in {1..20}; do
    if [[ -n "$(find "$spool" -maxdepth 1 -type f -name '.ready-*' -mmin -0.5 -print -quit)" ]]; then break; fi
    sleep 1
done
systemctl is-active --quiet ats-beta-amd2.service
[[ -n "$(find "$spool" -maxdepth 1 -type f -name '.ready-*' -mmin -0.5 -print -quit)" ]] || fail 'AMD2 heartbeat missing'
trap - EXIT INT TERM
printf 'DEPLOYED %s AMD2 service ready, capture settings unchanged\n' "$(repo rev-parse --short HEAD)"
curl -fsS --max-time 5 http://127.0.0.1:9130/health/ready
printf '\n'
systemctl is-active "$scheduler" "${workers[@]}" ats-beta-amd2.service
asterisk -rx 'core show channels count'
