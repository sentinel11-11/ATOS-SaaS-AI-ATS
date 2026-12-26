#!/usr/bin/env bash
# Disposable container only: exercise managed upgrades without touching a PBX.
set -euo pipefail
addgroup -S asterisk
adduser -D ats-beta
mkdir -p /opt/ats-beta/deploy/{asterisk/agi,ubuntu} /tmp/agi /etc/asterisk /etc/systemd/system
cp /input/deploy/asterisk/agi/ats_return_call.py /opt/ats-beta/deploy/asterisk/agi/
cp /input/deploy/asterisk/extensions-ats-beta-return-call.conf /opt/ats-beta/deploy/asterisk/
cp /input/deploy/ubuntu/ats-beta-return-call.{socket,service} /opt/ats-beta/deploy/ubuntu/
cat >/usr/bin/asterisk <<'STUB'
#!/bin/sh
case "$*" in
  '-rx core show settings') echo '  AGI Scripts directory: /tmp/agi';;
  '-rx core show channels count') if test -f /tmp/active; then echo '1 active channels'; else echo '0 active channels'; fi;;
  '-rx dialplan reload') echo 'dialplan reload' >>/tmp/events;;
  *) exit 12;;
esac
STUB
cat >/usr/bin/systemctl <<'STUB'
#!/bin/sh
printf 'systemctl %s\n' "$*" >>/tmp/events
STUB
chmod +x /usr/bin/asterisk /usr/bin/systemctl
touch /tmp/events
installer=/input/deploy/ubuntu/install-return-call.sh
target=/etc/asterisk/extensions-ats-beta-return-call.conf
bash "$installer"
cmp "$target" /input/deploy/asterisk/extensions-ats-beta-return-call.conf
cp /input/tests/fixtures/return-call-v1.conf "$target"
if bash "$installer"; then exit 1; fi
cmp "$target" /input/tests/fixtures/return-call-v1.conf

touch /tmp/active
: >/tmp/events
if bash "$installer" --update; then exit 1; fi
test ! -s /tmp/events
cmp "$target" /input/tests/fixtures/return-call-v1.conf
rm /tmp/active

printf '; private customization\n' >>"$target"
cp "$target" /tmp/private-dialplan
if bash "$installer" --update; then exit 1; fi
cmp "$target" /tmp/private-dialplan
rm "$target"
ln -s /input/tests/fixtures/return-call-v1.conf "$target"
if bash "$installer" --update; then exit 1; fi
rm "$target"
cp /input/tests/fixtures/return-call-v1.conf "$target"
cp /input/tests/fixtures/return-call-agi-v1.py /tmp/agi/ats_return_call.py
printf 'trunk sentinel\n' >/etc/asterisk/pjsip-ats-customer.conf
bash "$installer" --update
cmp "$target" /input/deploy/asterisk/extensions-ats-beta-return-call.conf
cmp /var/lib/ats-beta/backups/return-call-*/extensions-ats-beta-return-call.conf /input/tests/fixtures/return-call-v1.conf
grep -Fxq 'systemctl restart ats-beta-return-call.service' /tmp/events
grep -Fxq 'dialplan reload' /tmp/events
if grep -Fq 'restart asterisk' /tmp/events; then exit 1; fi
grep -Fxq 'trunk sentinel' /etc/asterisk/pjsip-ats-customer.conf
bash "$installer" --update
cp /input/tests/fixtures/return-call-v2.conf "$target"
bash "$installer" --update
cmp "$target" /input/deploy/asterisk/extensions-ats-beta-return-call.conf
cmp /tmp/agi/ats_return_call.py /input/deploy/asterisk/agi/ats_return_call.py
printf '# customer modification\n' >> /tmp/agi/ats_return_call.py
if bash "$installer" --update; then exit 1; fi
grep -Fxq '# customer modification' /tmp/agi/ats_return_call.py
printf 'Managed return-call upgrade, backup, live-call guard and private config preservation passed\n'
