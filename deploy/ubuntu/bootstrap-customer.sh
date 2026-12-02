#!/usr/bin/env bash
# Standalone entry point for a new customer's clean Ubuntu VPS.
set -Eeuo pipefail
umask 0077
[[ "$(id -u)" == 0 ]] || { echo 'Run as root.' >&2; exit 1; }
source /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 && "$(uname -m)" == x86_64 ]] || {
  echo 'A clean Ubuntu 24.04 x86_64 server is required.' >&2; exit 1;
}
[[ "$#" == 2 && "$1" == --config && -f "$2" && ! -L "$2" ]] || {
  echo 'Usage: bootstrap-customer.sh --config /root/customer.json' >&2; exit 1;
}
config="$(realpath "$2")"
[[ "$(stat -c %a "$config")" == 600 ]] || { echo 'Set chmod 600 on the private customer profile.' >&2; exit 1; }
if [[ -e /etc/ats-beta/ats.env || -e /etc/asterisk || -L /etc/asterisk ]] || command -v asterisk >/dev/null; then
  echo 'This entry point is for a new VPS. Preserve the existing ATS/Asterisk configuration.' >&2; exit 1;
fi
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
apt-get update
apt-get install -y --no-install-recommends git python3 ca-certificates
if [[ ! -e /opt/ats-beta ]]; then
  git clone --branch main --single-branch https://github.com/sentinel11-11/ATOS-SaaS-AI-ATS.git /opt/ats-beta
else
  [[ ! -L /opt/ats-beta && -f /opt/ats-beta/deploy/ubuntu/install-customer.sh ]] || {
    echo 'Choose a clean /opt/ats-beta checkout; existing files were preserved.' >&2; exit 1;
  }
  [[ "$(git -C /opt/ats-beta remote get-url origin)" == https://github.com/sentinel11-11/ATOS-SaaS-AI-ATS.git ]] || {
    echo 'The existing checkout is from another repository.' >&2; exit 1;
  }
  [[ -z "$(git -C /opt/ats-beta status --porcelain)" ]] || { echo 'Preserve local checkout changes before installation.' >&2; exit 1; }
fi
exec bash /opt/ats-beta/deploy/ubuntu/install-customer.sh --config "$config"
