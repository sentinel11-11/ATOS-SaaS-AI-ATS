#!/bin/bash
# Scoped deployment to an existing Ubuntu customer installation with a published
# V6 callback. Use the named host, main at ccdc3f4 and a pinned main target.
set -Eeuo pipefail
trap 'printf "FAILED at line %d (status %d)\n" "$LINENO" "$?" >&2' ERR
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
umask 077
app=/opt/ats-beta
old=ccdc3f416131e8dac3d72fca1e3cf9ada66cb4c7
candidate=de5dee989e7d68aff029952803ee9a232c4f1ebc
pbx=/etc/asterisk
dial=$pbx/extensions-ats-beta.conf
callback=$pbx/extensions-ats-beta-callback.conf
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
    state=$(asterisk -rx 'core show channels count') || return 1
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
    local changes
    [[ "$(repo branch --show-current)" == main && "$(repo rev-parse HEAD)" == "$old" ]] || fail 'Unexpected source revision'
    changes=$(repo status --porcelain)
    [[ -z "$changes" ]] || fail 'Preserve local changes before updating'
    [[ "$(repo rev-parse origin/main)" == "$candidate" ]] || fail 'Unexpected upstream main'
}
# Only handle the direct includes emitted by customer-setup. Some installations
# also have an identical callback appended to the base file by install-amd.
# Keep the separate include authoritative, never rewrite extensions.conf.
check_layout() {
    python3 -IB - "$pbx" "$release" <<'PY'
import re
import sys
from pathlib import Path
pbx, release = map(Path, sys.argv[1:])
def stop(message):
    raise SystemExit("STOP " + message)
def read(name):
    p = pbx / name
    if p.is_symlink() or not p.is_file():
        stop("Review " + name)
    return p.read_bytes()
base = "extensions-ats-beta.conf"
separate = "extensions-ats-beta-callback.conf"
expected = [base, separate, "extensions-ats-beta-return-call.conf", "extensions-ats-customer.conf"]
root = read("extensions.conf")
if re.search(rb"(?mi)^[ \t]*\[ats-beta", root):
    stop("Review inline contexts in extensions.conf")
directives = [s.strip() for s in root.decode().splitlines() if s.lstrip().startswith("#")]
if directives != [f'#include "{name}"' for name in expected]:
    stop("Review extensions.conf includes before deployment")
for name in expected[2:]:
    if re.search(rb"(?mi)^[ \t]*(?:#|\[ats-beta(?:\]|-amd|-answer|-callback|-webrtc-deny))", read(name)):
        stop("Review other callback definitions in " + name)
original = read(base).rstrip()
standard = (release / "deploy/asterisk" / base).read_bytes().rstrip()
v6 = (release / "tests/fixtures/mobile-callback-v6.conf").read_bytes().rstrip()
if read(separate).rstrip() != v6:
    stop("Separate callback differs from published V6")
if original == standard:
    print("separate")
elif original.endswith(b"\n" + v6) and original[:-len(v6)].rstrip() == standard:
    print("duplicate")
else:
    stop("Base dialplan differs from published V6 layout")
PY
}
# Replace regular files atomically, retaining the original mode and owner.
replace_dial_file() {
    local tmp
    tmp=$(mktemp "$pbx/.amd2.XXXXXXXX") || return 1
    cp -a "$2" "$tmp" && cat "$1" > "$tmp" && mv -T "$tmp" "$2"
}
loaded_v8() {
    local live
    live=$(asterisk -rx 'dialplan show ats-beta-amd') || return 1
    [[ "$live" == *ATS_AMD2* && "$live" == *'Originate('* && "$live" != *'TryExec(AMD('* ]] &&
        asterisk -rx 'dialplan show ats-beta-amd-spy' | grep -F 'ChanSpy(' >/dev/null &&
        asterisk -rx 'dialplan show ats-beta-amd-observe' | grep -F 'TryExec(AMD(' >/dev/null &&
        asterisk -rx 'dialplan show ats-beta-callback-answered' | grep -F 'Gosub(ats-beta-amd' >/dev/null &&
        asterisk -rx 'dialplan show ats-beta-callback-browser' | grep -F 'Dial(PJSIP/' >/dev/null &&
        asterisk -rx 'dialplan show ats-beta-callback-customer' | grep -F 'Dial(PJSIP/' >/dev/null
}
[[ "$(id -u)" == 0 && "$#" -ge 1 && "$#" -le 2 ]] || fail 'Usage: rollout-amd2-v6.sh HOST [--apply]'
[[ "$1" == "$(hostname -s)" ]] || fail 'Wrong VPS'
[[ -z "${2:-}" || "$2" == --apply ]] || fail 'Unexpected option'
cd "$app"
exec 9>/run/lock/ats-beta-amd2.lock
flock -n 9 || fail 'Deployment already in progress'
verify_main
repo merge-base --is-ancestor "$old" "$candidate"
repo diff --quiet "$old" "$candidate" -- migrations pyproject.toml uv.lock frontend/package.json frontend/package-lock.json || fail 'Use full updater'
[[ "$(sql 'SELECT version_num FROM alembic_version')" == 0022 ]] || fail 'Unexpected database revision'
[[ "$(sql 'SELECT max_channels FROM tenants')" == 3 ]] || fail 'Expected one three-channel organization'
grep -Fxq 'ATS_DATABASE_URL=postgresql+psycopg://ats-beta@/ats_beta?host=/var/run/postgresql' /etc/ats-beta/ats.env || fail 'Non-standard database'
[[ -s frontend/dist/index.html && -x frontend/node_modules/.bin/vite ]] || fail 'Frontend files missing'
for path in frontend/dist "$dial" "$callback" "$spool"; do
    [[ "$(realpath -m "$path")" == "$(realpath -ms "$path")" ]] || fail 'Review symlinks before switching'
done
for path in "$unit" "$rule" "$spool" "$unit.d"; do
    [[ ! -e "$path" && ! -L "$path" ]] || fail "Already exists, preserve $path"
done
for service in asterisk "$scheduler" "${workers[@]}" systemd-tmpfiles-clean.timer; do
    systemctl is-active --quiet "$service" || fail "Inactive $service"
done
as_ats test -w "${spool%/*}" || fail 'Check recording directory permissions'
runuser -u asterisk -- test -w "${spool%/*}" || fail 'Asterisk cannot write recordings'
# 4 GiB + 3 x 7200 seconds x 64000 bytes, then allow for staging and a database dump.
free_bytes=$(df -B1 --output=avail "$pbx" | tail -1)
db_size=$(sql 'SELECT pg_database_size(current_database())')
[[ "$db_size" =~ ^[0-9]+$ && "$free_bytes" -gt $((7*1024**3 + db_size)) ]] || fail 'Insufficient free space'
[[ "$(stat -c %d "$pbx")" == "$(stat -c %d /root)" && "$(stat -c %d "$pbx")" == "$(stat -c %d "${spool%/*}")" ]] || fail 'Review separate storage'
ready || fail 'Existing API not ready'
idle || fail 'Active channels or unresolved reservations'
as_ats .venv/bin/python -IB -c 'from pathlib import Path; import ats; assert Path(ats.__file__).resolve().parent == Path("/opt/ats-beta/src/ats")'
release=$(mktemp -d /root/ats-amd2-v6.XXXXXXXX)
printf 'Private deployment folder %s\n' "$release"
repo archive "$candidate" scripts/install-amd.py scripts/install-mobile-callback.py \
  deploy/asterisk/extensions-ats-beta{,-callback}.conf tests/fixtures/mobile-callback-v6.conf \
  deploy/ubuntu/ats-beta-amd2{.service,-tmpfiles.conf} | tar -xf - -C "$release"
layout=$(check_layout)
.venv/bin/python -IB "$release/scripts/install-amd.py" --check
asterisk -rx 'dialplan show ats-beta-amd' | grep -F 'TryExec(AMD(' >/dev/null || fail 'Expected live V6'
systemd-analyze verify "$release/deploy/ubuntu/ats-beta-amd2.service"
printf 'CHECKED layout=%s V6, schema 0022, no active calls or reservations\n' "$layout"
[[ "${2:-}" == --apply ]] || exit 0

stage=$(as_ats mktemp -d /var/lib/ats-beta/amd2-stage.XXXXXXXX)
printf 'Staging frontend %s\n' "$stage"
[[ "$(stat -c %d frontend/dist)" == "$(stat -c %d "$stage")" ]] || fail 'Staging must share the frontend filesystem'
repo archive "$candidate" frontend | as_ats tar -x -C "$stage"
as_ats ln -s "$app/frontend/node_modules" "$stage/frontend/node_modules"
node_dir=/opt/ats-beta-tools/node-v24.19.0-linux-x64/bin
systemd-run --quiet --wait --collect --pipe -p User=ats-beta -p Group=ats-beta \
    -p MemoryMax=640M -p Nice=10 -p RuntimeMaxSec=180 -p WorkingDirectory="$stage/frontend" \
    --setenv=PATH="$node_dir:/usr/bin:/bin" --setenv=NODE_OPTIONS=--max-old-space-size=448 \
    --setenv=RAYON_NUM_THREADS=1 "$node_dir/npm" run build
[[ -s "$stage/frontend/dist/index.html" && -s "$stage/frontend/dist/assets/index-DMHknXjz.js" ]] || fail 'Unexpected UI build'
for asset in frontend/dist/assets/*; do
    if [[ -f "$asset" && ! -e "$stage/frontend/dist/assets/${asset##*/}" ]]; then
        as_ats cp -p "$asset" "$stage/frontend/dist/assets/"
    fi
done
backup=$release/before
mkdir -m 0700 "$backup"
printf '%s\n' "$old" >"$backup/revision"
cp -a "$dial" "$callback" "$pbx/extensions.conf" /etc/ats-beta/ats.env "$backup/"
as_ats pg_dump -w -h /var/run/postgresql -Fc ats_beta >"$backup/ats_beta.dump"
pg_restore --list "$backup/ats_beta.dump" >/dev/null
printf 'Private backup %s\n' "$backup"
verify_main
[[ "$(check_layout)" == "$layout" ]] || fail 'Dialplan changed'
idle || fail 'A call started during preparation'

paused=0 stopped=0 changed=0 previous=0 detached=0 extra=0
recover() {
    local rc=$?
    trap - EXIT INT TERM ERR
    set +e
    if (( rc != 0 )); then
        printf 'Interrupted. Backup %s, frontend %s\n' "$backup" "$stage"
        if (( extra )); then systemctl disable --now ats-beta-amd2.service; fi
        if (( stopped )); then
            if (( detached || changed || previous )) && idle; then
                systemctl stop "${workers[@]}"
                if idle; then
                    if (( detached )); then
                        if [[ "$(repo rev-parse main)" == "$candidate" ]]; then
                            repo switch --detach "$old" && repo update-ref refs/heads/main "$old" "$candidate"
                        fi
                        repo switch main || echo 'CHECK GIT REVISION'
                    fi
                    if (( previous )) && [[ -d "$stage/previous-dist" ]]; then
                        if [[ -d frontend/dist ]]; then as_ats mv -T frontend/dist "$stage/failed-dist"; fi
                        as_ats mv -T "$stage/previous-dist" frontend/dist || echo 'CHECK FRONTEND'
                    fi
                    if (( changed )); then
                        replace_dial_file "$backup/extensions-ats-beta.conf" "$dial" &&
                          replace_dial_file "$backup/extensions-ats-beta-callback.conf" "$callback" &&
                          asterisk -rx 'dialplan reload' || echo 'CHECK DIALPLAN'
                    fi
                else
                    echo 'Manual review: call or reservation appeared, skipped rollback'
                fi
            elif (( detached || changed || previous )); then
                echo 'Manual review: could not confirm idle, skipped rollback'
            fi
            systemctl start "${workers[@]}"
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
stopped=1
systemctl stop "${workers[@]}"
idle || fail 'Call detected while stopping workers'
verify_main
[[ "$(check_layout)" == "$layout" ]] || fail 'Dialplan changed'
detached=1
repo switch --no-overwrite-ignore --detach "$candidate"
previous=1
as_ats mv -T frontend/dist "$stage/previous-dist"
as_ats mv -T "$stage/frontend/dist" frontend/dist
idle || fail 'Call detected before V8'
changed=1
replace_dial_file "$release/deploy/asterisk/extensions-ats-beta-callback.conf" "$callback"
if [[ "$layout" == duplicate ]]; then
    replace_dial_file "$release/deploy/asterisk/extensions-ats-beta.conf" "$dial"
fi
idle || fail 'Call detected before dialplan reload'
asterisk -rx 'dialplan reload'
loaded_v8 || fail 'Could not verify parallel AMD in Asterisk'
systemctl start "${workers[@]}"
ready || fail 'Updated API not ready'
for service in "${workers[@]}"; do systemctl is-active --quiet "$service"; done
repo fetch --no-tags . "$candidate:refs/heads/main"
repo switch --no-overwrite-ignore main
[[ "$(repo rev-parse HEAD)" == "$candidate" ]] || fail 'Unexpected main after switch'
systemctl start "$scheduler"
systemctl is-active --quiet "$scheduler"
paused=0
stopped=0
printf 'ATS UPDATED main=%s V8, starting independent analyzer\n' "$(repo rev-parse --short HEAD)"
# From here on a failure of the optional analyzer must not interrupt telephony.
install -m 0644 "$release/deploy/ubuntu/ats-beta-amd2-tmpfiles.conf" "$rule"
systemd-tmpfiles --create ats-beta-amd2.conf
install -m 0644 "$release/deploy/ubuntu/ats-beta-amd2.service" "$unit"
systemctl daemon-reload
extra=1
systemctl enable --now ats-beta-amd2.service
for i in {1..25}; do
    if [[ -n "$(find "$spool" -maxdepth 1 -type f -name '.ready-*' -mmin -0.5 -print -quit)" ]]; then break; fi
    sleep 1
done
systemctl is-active --quiet ats-beta-amd2.service
[[ -n "$(find "$spool" -maxdepth 1 -type f -name '.ready-*' -mmin -0.5 -print -quit)" ]] || fail 'AMD2 heartbeat missing'
trap - EXIT INT TERM
curl -fsS --max-time 5 http://127.0.0.1:9130/health/ready
printf '\n'
for service in "$scheduler" "${workers[@]}" ats-beta-amd2.service; do
    systemctl is-active --quiet "$service" || fail "Inactive $service"
done
asterisk -rx 'core show channels count'
repo status -sb
printf 'DEPLOYED main=%s V8 AMD2 ready, capture settings unchanged\n' "$(repo rev-parse --short HEAD)"
