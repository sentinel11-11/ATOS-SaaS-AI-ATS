#!/usr/bin/env bash
# Install the local return-call bridge after upgrading the database.
set -euo pipefail
mode=${1:-}
[[ $# -le 1 && ( -z "$mode" || "$mode" == --update ) ]] || { echo 'Usage: install-return-call.sh [--update]' >&2; exit 1; }
umask 0077
[[ "$(id -u)" == 0 ]] || { echo 'Run as root.' >&2; exit 1; }
cd /opt/ats-beta
getent group asterisk >/dev/null
id ats-beta >/dev/null
agi_dir="$(asterisk -rx 'core show settings' | awk -F: '/AGI Scripts directory/ {sub(/^[[:space:]]+/, "", $2); sub(/[[:space:]]+$/, "", $2); print $2; exit}')"
[[ "$agi_dir" == /* && -d "$agi_dir" ]] || { echo 'Cannot determine the Asterisk AGI directory.' >&2; exit 1; }

sources=(
  deploy/asterisk/agi/ats_return_call.py
  deploy/asterisk/extensions-ats-beta-return-call.conf
  deploy/ubuntu/ats-beta-return-call.socket
  deploy/ubuntu/ats-beta-return-call.service
)
targets=(
  "$agi_dir/ats_return_call.py"
  /etc/asterisk/extensions-ats-beta-return-call.conf
  /etc/systemd/system/ats-beta-return-call.socket
  /etc/systemd/system/ats-beta-return-call.service
)
for i in "${!targets[@]}"; do
  if [[ -L "${targets[i]}" ]]; then
    printf 'Review the existing file %s before installing.\n' "${targets[i]}" >&2
    exit 1
  fi
  if [[ -e "${targets[i]}" ]] && ! cmp -s "${sources[i]}" "${targets[i]}"; then
    # Only exact published versions of the AGI and dialplan may be replaced.
    # Private customer routes and the provider's PJSIP configuration stay intact.
    previous=$(sha256sum "${targets[i]}" | awk '{print $1}')
    case "$mode:$i:$previous" in
      --update:0:a7da1a445d7091deb456055255b12488ba0955cdc13723778adbc2289de6a987|\
      --update:1:34c518bbb83f6aaf8b8e63a4bc47ae0d913e512ea8443e90adf2a6c21b6b57dd|\
      --update:1:1c467c73ecf8f8e93b961fb4070fd152b634da27292c4f442b2f21d8baa9db71) ;;
      *)
        printf 'Review the existing file %s before installing.\n' "${targets[i]}" >&2
        exit 1
        ;;
    esac
  fi
done
if [[ "$mode" == --update ]]; then
  channels=$(asterisk -rx 'core show channels count')
  [[ "$channels" =~ (^|$'\n')0\ active\ channels($|$'\n') ]] || { echo 'Finish current calls before updating the return-call route.' >&2; exit 1; }
  backup_dir="/var/lib/ats-beta/backups/return-call-$(date -u +%Y%m%dT%H%M%S)-$$"
  install -d -o root -g root -m 0700 "$backup_dir"
  for target in "${targets[@]}"; do
    if [[ -f "$target" ]]; then cp -a -- "$target" "$backup_dir/"; fi
  done
  printf 'Return-call backup: %s\n' "$backup_dir"
fi
install -o root -g asterisk -m 0750 "${sources[0]}" "${targets[0]}"
install -o root -g asterisk -m 0640 "${sources[1]}" "${targets[1]}"
for i in 2 3; do
  install -o root -g root -m 0644 "${sources[i]}" "${targets[i]}"
done
systemctl daemon-reload
systemctl enable --now ats-beta-return-call.socket
if [[ "$mode" == --update ]]; then
  systemctl restart ats-beta-return-call.service
  asterisk -rx 'dialplan reload'
  printf 'Return-call service and managed dialplan updated.\n'
else
  systemctl start ats-beta-return-call.service
  printf 'Return-call lookup is installed. Add the include and Gosub on the intended Multicom inbound DID.\n'
fi
