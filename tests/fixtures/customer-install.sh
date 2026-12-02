#!/usr/bin/env bash
# Offline control-flow fixture, executed only in a disposable container.
set -euo pipefail
cat >/etc/os-release <<'OS'
ID=ubuntu
VERSION_ID=24.04
OS
mkdir -p /opt/ats-beta /etc/systemd/system /var/lib/ats-beta /root
cp -a /input/deploy /opt/ats-beta/
mkdir -p /opt/ats-beta/scripts
touch /tmp/customer-events /tmp/certbot-fail-once
chmod 666 /tmp/customer-events
cat >/usr/bin/python3 <<'SCRIPT'
#!/bin/sh
test "$1" = scripts/customer-setup.py
test "$2" = verify
if test "$5" = --field; then
  if test "$6" = operators; then
    grep '"operators":' "$4/plan.json" | sed -E 's/.*: *([0-9]+).*/\1/'
  else
    grep "\"$6\":" "$4/plan.json" | head -n 1 | cut -d '"' -f 4
  fi
fi
SCRIPT
cat >/usr/bin/systemctl <<'SCRIPT'
#!/bin/sh
printf 'systemctl %s\n' "$*" >>/tmp/customer-events
SCRIPT
cat >/usr/bin/apt-get <<'SCRIPT'
#!/bin/sh
printf 'apt-get %s\n' "$*" >>/tmp/customer-events
if ! id asterisk >/dev/null 2>&1; then adduser -D -h /var/lib/asterisk asterisk; fi
mkdir -p /etc/asterisk /var/lib/asterisk/agi-bin
cp /tmp/asterisk-command /usr/bin/asterisk
chmod +x /usr/bin/asterisk
SCRIPT
cat >/tmp/asterisk-command <<'SCRIPT'
#!/bin/sh
case "$2" in
  'core show settings') printf 'AGI Scripts directory: /var/lib/asterisk/agi-bin\n' ;;
  'core show channels count') printf '0 active channels\n0 active calls\n' ;;
  'core show application AMD') printf '[Syntax]\nAMD()\n' ;;
  *) exit 10 ;;
esac
SCRIPT
cat >/usr/bin/usermod <<'SCRIPT'
#!/bin/sh
test "$1" = -a && test "$2" = -G
if ! id -nG "$4" | tr ' ' '\n' | grep -Fxq "$3"; then addgroup "$4" "$3"; fi
SCRIPT
cat >/usr/bin/runuser <<'SCRIPT'
#!/bin/sh
test "$1" = -u
user=$2
shift 3
exec /usr/local/bin/gosu "$user" "$@"
SCRIPT
cat >/usr/bin/certbot <<'SCRIPT'
#!/bin/sh
printf 'certificate request\n' >>/tmp/customer-events
if test -f /tmp/certbot-fail-once; then rm /tmp/certbot-fail-once; exit 1; fi
while test "$#" -gt 0; do
  if test "$1" = --domain; then domain=$2; break; fi
  shift
done
test -n "$domain"
mkdir -p "/etc/letsencrypt/live/$domain"
printf 'fixture certificate\n' >"/etc/letsencrypt/live/$domain/fullchain.pem"
printf 'fixture key\n' >"/etc/letsencrypt/live/$domain/privkey.pem"
SCRIPT
cat >/usr/bin/nginx <<'SCRIPT'
#!/bin/sh
test "$1" = -t
test -s /etc/nginx/sites-available/ats-customer
printf 'nginx verified\n' >>/tmp/customer-events
SCRIPT
cat >/usr/bin/curl <<'SCRIPT'
#!/bin/sh
printf 'health probe\n' >>/tmp/customer-events
printf '{"ready":true}\n'
SCRIPT
cat >/opt/ats-beta/deploy/ubuntu/install-beta.sh <<'SCRIPT'
#!/bin/sh
set -eu
umask 0022
adduser -D -h /var/lib/ats-beta ats-beta
mkdir -p /opt/ats-beta/.venv/bin /etc/ats-beta
printf 'initial app install\n' >>/tmp/customer-events
printf 'ATS_LIVE_CALLS_ENABLED=false\n' >/etc/ats-beta/ats.env
cat >/opt/ats-beta/.venv/bin/python <<'PYTHON'
#!/bin/sh
if test "$1" = -m && test "$2" = ats.provisioning; then
  test -r "$4"
  printf 'customer seeded\n' >>/tmp/customer-events
elif test "$1" = scripts/install-amd.py || test "$1" = scripts/install-widget-webrtc.py; then
  test -s /etc/asterisk/pjsip.conf
  printf 'private PBX devices prepared\n' >>/tmp/customer-events
else
  exit 11
fi
PYTHON
chmod +x /opt/ats-beta/.venv/bin/python
SCRIPT
chmod +x /usr/bin/python3 /usr/bin/systemctl /usr/bin/apt-get /usr/bin/usermod /usr/bin/runuser /usr/bin/certbot /usr/bin/nginx /usr/bin/curl

# Certificate failure leaves the bundle reusable; no completed marker is written.
if bash /opt/ats-beta/deploy/ubuntu/install-customer.sh --bundle /input/bundle; then exit 1; fi
test ! -f /etc/ats-beta/customer-install.complete
test -s /etc/ats-beta/customer-install.id
test -s /etc/asterisk/pjsip-ats-customer.conf
test ! -f /var/lib/ats-beta/customer-seed.json
test "$(grep -c 'initial app install' /tmp/customer-events)" = 1
before="$(sha256sum /etc/asterisk/pjsip-ats-customer.conf)"

# Resume the same customer without regenerating identities or passwords.
bash /opt/ats-beta/deploy/ubuntu/install-customer.sh --bundle /input/bundle
test -s /etc/ats-beta/customer-install.complete
test "$before" = "$(sha256sum /etc/asterisk/pjsip-ats-customer.conf)"
test "$(grep -c 'initial app install' /tmp/customer-events)" = 1
grep -q 'ATS_LIVE_CALLS_ENABLED=false' /etc/ats-beta/ats.env
grep -q '^listen\|listen 443 ssl' /etc/nginx/sites-available/ats-customer
test "$(stat -c %a /etc/ats-beta/ats.env)" = 640
test "$(stat -c %G /etc/ats-beta/ats.env)" = ats-beta
test "$(stat -c %G /etc/asterisk/pjsip-ats-customer.conf)" = asterisk
events="$(wc -l </tmp/customer-events)"

# A successful installation cannot be accidentally rerun as an updater.
if bash /opt/ats-beta/deploy/ubuntu/install-customer.sh --bundle /input/bundle; then exit 1; fi
test "$(wc -l </tmp/customer-events)" = "$events"
printf 'different-customer\n' >/etc/ats-beta/customer-install.id
if bash /opt/ats-beta/deploy/ubuntu/install-customer.sh --bundle /input/bundle; then exit 1; fi
test "$(wc -l </tmp/customer-events)" = "$events"
printf 'Customer install isolation, resume, permissions and completion guards passed\n'
