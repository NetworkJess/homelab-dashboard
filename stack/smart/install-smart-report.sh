#!/usr/bin/env bash
# install-smart-report.sh — weekly SMART scan on pve-main, alerts to ntfy.
#
#   sudo bash install-smart-report.sh --topic YOUR_NTFY_TOPIC [--server https://ntfy.sh]
#
# Installs smartmontools if needed, drops smart-report.py + units, enables the
# timer, and runs one scan immediately so you see the output.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOPIC=""; SERVER="https://ntfy.sh"

while [ $# -gt 0 ]; do
  case "$1" in
    --topic)  TOPIC="$2"; shift 2 ;;
    --server) SERVER="$2"; shift 2 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "unknown arg: $1"; exit 1 ;;
  esac
done
[ "$(id -u)" -eq 0 ] || { echo "run as root"; exit 1; }
[ -n "$TOPIC" ] || { echo "--topic is required (your ntfy topic)"; exit 1; }

command -v smartctl >/dev/null 2>&1 || {
  echo "== installing smartmontools"
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq smartmontools >/dev/null
}

echo "== installing files"
install -m 755 "$HERE/smart-report.py" /usr/local/bin/smart-report.py
install -m 644 "$HERE/smart-report.service" "$HERE/smart-report.timer" /etc/systemd/system/
umask 077
printf 'NTFY_SERVER=%s\nNTFY_TOPIC=%s\n' "$SERVER" "$TOPIC" > /etc/smart-report.env
umask 022

echo "== enabling weekly timer (Mon 03:15)"
systemctl daemon-reload
systemctl enable --now smart-report.timer

echo "== first scan"
systemctl start smart-report.service
sleep 2
tail -n 12 /var/log/smart-report.log 2>/dev/null || true
echo
echo "next runs:"; systemctl list-timers smart-report.timer --no-pager | head -3
echo
echo "test push:  sudo python3 /usr/local/bin/smart-report.py --test"
