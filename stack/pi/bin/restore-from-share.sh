#!/usr/bin/env bash
# restore-from-share.sh — put a pi-monitor snapshot back onto a fresh SD card.
#
#   sudo ./restore-from-share.sh                 # newest snapshot
#   sudo ./restore-from-share.sh 20261216-033000 # a specific one
#   sudo ./restore-from-share.sh --list
#
# Assumes the bundle has already been installed once (provision.sh), so users,
# packages, tmpfs mount and the SMB credentials exist. This restores the parts
# provision.sh cannot: the live services.json, the private overlays and their
# apply scripts, the keys' public halves, the /etc env files and the units.
set -eu

HOST="${BACKUP_HOST:-192.168.1.120}"
USER_AT="${BACKUP_USER:-root}"
DEST="${BACKUP_DEST:-/workspace/backups/pi-monitor}"
KEY_SRC=/opt/homelab/backup/id_ed25519
SSH="ssh -i $KEY_SRC -o BatchMode=yes -o StrictHostKeyChecking=accept-new"

say() { printf '\033[1;35m==\033[0m %s\n' "$*"; }
[ "$(id -u)" -eq 0 ] || { echo "run as root"; exit 1; }

if [ "${1:-}" = "--list" ]; then
  $SSH -o UserKnownHostsFile=/root/.ssh/known_hosts "$USER_AT@$HOST" "ls -1d '$DEST/snapshots'/*/ 2>/dev/null | xargs -r -n1 basename"
  exit 0
fi

SNAP="${1:-}"
if [ -z "$SNAP" ]; then
  SNAP=$($SSH -o UserKnownHostsFile=/root/.ssh/known_hosts "$USER_AT@$HOST" "ls -1d '$DEST/snapshots'/*/ | tail -1 | xargs basename")
fi
SRC="$DEST/snapshots/$SNAP"
say "restoring $SNAP"

say "services + overlays -> /opt/homelab"
rsync -a --numeric-ids -e "$SSH -o UserKnownHostsFile=/root/.ssh/known_hosts" \
  "$USER_AT@$HOST:$SRC/opt-homelab/" /opt/homelab/
chown -R homelab:homelab /opt/homelab
chmod 755 /opt/homelab/bin/*.sh /opt/homelab/*/apply.sh 2>/dev/null || true

say "secrets -> /etc (600)"
rsync -a --numeric-ids -e "$SSH -o UserKnownHostsFile=/root/.ssh/known_hosts" \
  "$USER_AT@$HOST:$SRC/etc/" /etc/
chown root:root /etc/homelab-*.env
chmod 600 /etc/homelab-*.env

say "units"
rsync -a --numeric-ids -e "$SSH -o UserKnownHostsFile=/root/.ssh/known_hosts" \
  "$USER_AT@$HOST:$SRC/units/" /etc/systemd/system/
systemctl daemon-reload

say "cutover"
systemctl enable --now homelab-dashboard console openrouter-stats wake-api gamesbox-ctl irmc-ctl
systemctl enable --now homelab-alerts.timer homelab-flush.timer homelab-sync.timer homelab-backup.timer
systemctl restart homelab-dashboard

say "verify"
sleep 3
for u in 8090/api/status 8091/health 8787/api/metrics 8794/health 8795/health; do
  printf '  %-22s %s\n' "$u" "$(curl -s -o /dev/null -m 8 -w '%{http_code}' "http://127.0.0.1:$u" || true)"
done
echo
echo "  keys: /opt/homelab/gamesbox-ctl/id_ed25519 and backup/id_ed25519 are NOT in the"
echo "  snapshot (private keys). Regenerate them and re-add the public halves:"
echo "    ssh-keygen -t ed25519 -N '' -f /opt/homelab/gamesbox-ctl/id_ed25519"
echo "    then append the .pub to admin@gamesbox:~/.ssh/authorized_keys"
echo "    ssh-keygen -t ed25519 -N '' -f /opt/homelab/backup/id_ed25519"
echo "    then append the .pub to root@192.168.1.120:~/.ssh/authorized_keys"
