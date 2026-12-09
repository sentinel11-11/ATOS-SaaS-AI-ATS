#!/usr/bin/env bash
# Initial dedicated customer installation; never use on the existing production VPS.
set -Eeuo pipefail
umask 0077
[[ "$(id -u)" == 0 ]] || { echo 'Run as root.' >&2; exit 1; }
source /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 && "$(uname -m)" == x86_64 ]] || {
  echo 'A clean Ubuntu 24.04 x86_64 server is required.' >&2; exit 1;
}
cd /opt/ats-beta
bundle=
config=
while [[ $# -gt 0 ]]; do
  case "$1" in
    --bundle) bundle="${2:?Missing bundle directory}"; shift 2 ;;
    --config) config="${2:?Missing profile file}"; shift 2 ;;
    *) echo 'Usage: install-customer.sh --config /root/customer.json OR --bundle /root/customer-bundle' >&2; exit 1 ;;
  esac
done
[[ -n "$bundle" || -n "$config" ]] || { echo 'Specify --config or --bundle.' >&2; exit 1; }
[[ -z "$bundle" || -z "$config" ]] || { echo 'Choose --config or --bundle.' >&2; exit 1; }
if [[ -n "$config" ]]; then
  bundle="/root/ats-customer-$(date -u +%Y%m%dT%H%M%SZ)"
  python3 scripts/customer-setup.py render --config "$config" --output "$bundle"
fi
bundle="$(realpath "$bundle")"
python3 scripts/customer-setup.py verify --bundle "$bundle"
tenant_id="$(python3 scripts/customer-setup.py verify --bundle "$bundle" --field tenant_id)"
domain="$(python3 scripts/customer-setup.py verify --bundle "$bundle" --field domain)"
email="$(python3 scripts/customer-setup.py verify --bundle "$bundle" --field email)"
operator_count="$(python3 scripts/customer-setup.py verify --bundle "$bundle" --field operators)"
[[ "$domain" != *.example && "$domain" != *.invalid ]] || { echo 'Replace the example domain before installation.' >&2; exit 1; }
marker=/etc/ats-beta/customer-install.id
if [[ -e "$marker" ]]; then
  [[ ! -L "$marker" && "$(cat "$marker")" == "$tenant_id" ]] || { echo 'Another customer installation already owns this server.' >&2; exit 1; }
  [[ ! -e /etc/ats-beta/customer-install.complete ]] || { echo 'Customer already installed. Use update-beta.sh for application updates.' >&2; exit 1; }
else
  if [[ -e /etc/ats-beta/ats.env || -e /etc/asterisk || -L /etc/asterisk || -e /etc/nginx/sites-available/ats-customer ]] || command -v asterisk >/dev/null; then
    echo 'Existing ATS/Asterisk configuration found. Render a bundle for review; do not run the initial installer on this server.' >&2
    exit 1
  fi
  install -d -o root -g root -m 0755 /etc/ats-beta
  printf '%s\n' "$tenant_id" > "$marker"
fi
units=(ats-beta-api ats-beta-worker@scheduler ats-beta-worker@telephony ats-beta-worker@inbox ats-beta-worker@crm)
assert_asterisk_idle() {
  local state
  state="$(asterisk -rx 'core show channels count')"
  grep -Eq '^0 active channels[[:space:]]*$' <<<"$state" || {
    echo 'Asterisk has active or unverified channels; finish calls before resuming the initial setup.' >&2
    return 1
  }
}
wait_asterisk_ready() {
  local attempt output
  for attempt in {1..30}; do
    if output="$(asterisk -rx 'core show application AMD' 2>/dev/null)" && grep -Fq '[Syntax]' <<<"$output"; then return 0; fi
    sleep 1
  done
  echo 'Asterisk did not finish loading its applications. Check journalctl -u asterisk.' >&2
  return 1
}
trap 'systemctl stop "${units[@]}" || true; printf "Installation stopped. Private bundle is preserved: %s\nResume with --bundle after fixing the reported error.\n" "$bundle" >&2' ERR
if [[ ! -f /etc/ats-beta/ats.env || ! -x .venv/bin/python ]]; then
  bash deploy/ubuntu/install-beta.sh
fi
systemctl stop "${units[@]}"
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
apt-get update
apt-get install -y --no-install-recommends asterisk asterisk-core-sounds-en-wav nginx certbot
install -o root -g ats-beta -m 0640 "$bundle/ats.env" /etc/ats-beta/ats.env
install -o ats-beta -g ats-beta -m 0600 "$bundle/seed.json" /var/lib/ats-beta/customer-seed.json
runuser -u ats-beta -- env -i HOME=/var/lib/ats-beta LANG=C.UTF-8 PATH=/usr/bin:/bin \
  ATS_DATABASE_URL='postgresql+psycopg://ats-beta@/ats_beta?host=/var/run/postgresql' \
  /opt/ats-beta/.venv/bin/python -m ats.provisioning --seed /var/lib/ats-beta/customer-seed.json
rm /var/lib/ats-beta/customer-seed.json
systemctl start asterisk
wait_asterisk_ready
bash deploy/asterisk/install-beta-media.sh
bash deploy/ubuntu/install-return-call.sh
assert_asterisk_idle
systemctl stop asterisk
for name in pjsip.conf pjsip-ats-customer.conf extensions.conf extensions-ats-customer.conf manager.conf manager-ats-beta.conf http.conf rtp.conf modules.conf; do
  install -o root -g asterisk -m 0640 "$bundle/$name" "/etc/asterisk/$name"
done
for name in extensions-ats-beta.conf extensions-ats-beta-callback.conf; do
  install -o root -g asterisk -m 0640 "deploy/asterisk/$name" "/etc/asterisk/$name"
done
systemctl restart asterisk
wait_asterisk_ready
.venv/bin/python scripts/install-amd.py
if [[ "$operator_count" -gt 0 ]]; then .venv/bin/python scripts/install-widget-webrtc.py; fi
assert_asterisk_idle
systemctl restart asterisk ats-beta-return-call.service
wait_asterisk_ready
install -d -m 0755 /var/www/ats-acme /etc/nginx/sites-available /etc/nginx/sites-enabled
.venv/bin/python scripts/install-widget-webrtc.py --install-auto-sync
install -m 0644 "$bundle/nginx-http.conf" /etc/nginx/sites-available/ats-customer
if [[ -L /etc/nginx/sites-enabled/default && "$(readlink -f /etc/nginx/sites-enabled/default)" == /etc/nginx/sites-available/default ]]; then
  rm /etc/nginx/sites-enabled/default
fi
if [[ -e /etc/nginx/sites-enabled/ats-customer || -L /etc/nginx/sites-enabled/ats-customer ]]; then
  [[ -L /etc/nginx/sites-enabled/ats-customer && "$(readlink -f /etc/nginx/sites-enabled/ats-customer)" == /etc/nginx/sites-available/ats-customer ]] || {
    echo 'Preserve the existing nginx site before resuming.' >&2; exit 1;
  }
else
  ln -s /etc/nginx/sites-available/ats-customer /etc/nginx/sites-enabled/ats-customer
fi
nginx -t
systemctl enable --now nginx
systemctl reload nginx
certbot certonly --webroot -w /var/www/ats-acme --non-interactive --agree-tos --email "$email" --domain "$domain" --deploy-hook 'systemctl reload nginx'
systemctl enable --now certbot.timer
install -m 0644 "$bundle/nginx-https.conf" /etc/nginx/sites-available/ats-customer
nginx -t
systemctl reload nginx
systemctl enable --now asterisk
systemctl start "${units[@]}"
curl --fail --silent --show-error --retry 15 --retry-connrefused --retry-delay 1 http://127.0.0.1:9130/health/ready
printf '%s\n' "$tenant_id" > /etc/ats-beta/customer-install.complete
printf '\nCustomer installed: https://%s\nPrivate logins and SIP device credentials: %s/credentials.json\nSIP registration check: asterisk -rx "pjsip show registrations"\n' "$domain" "$bundle"
