#!/usr/bin/env bash
# backup-to-share.sh — snapshot everything that isn't in the bundle onto .120.
#
# What a re-image would otherwise cost you: the three private overlays, the
# gamesbox/iRMC keys, the six systemd units, the four /etc env files and the
# live services.json. Code alone is in pi-dashboard.tar.gz; this covers the rest.
#
# Destination: 192.168.1.120:/workspace/backups/pi-monitor/snapshots/<timestamp>/
#              (= \\192.168.1.120\homelab\backups\pi-monitor on the share's parent disk)
# Keeps the newest $KEEP snapshots. Runs as root from homelab-backup.timer.
set -eu

HOST="${BACKUP_HOST:-192.168.1.120}"
USER_AT="${BACKUP_USER:-root}"
DEST="${BACKUP_DEST:-/workspace/backups/pi-monitor}"
KEY="${BACKUP_KEY:-/opt/homelab/backup/id_ed25519}"
KEEP="${BACKUP_KEEP:-14}"
TS="$(date +%Y%m%d-%H%M%S)"
SNAP="$DEST/snapshots/$TS"

SSH="ssh -i $KEY -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10"
RSYNC="rsync -a --numeric-ids -e \"${SSH}\""

say() { printf '%s %s\n' "$(date -Is)" "$*"; }

# not being able to reach the backup target must never look like a crash loop
$SSH -o UserKnownHostsFile=/root/.ssh/known_hosts "$USER_AT@$HOST" "mkdir -p '$SNAP'" \
  || { say "cannot reach $HOST — backup skipped"; exit 0; }

say "snapshot $TS"

eval $RSYNC "'/opt/homelab/' '$USER_AT@$HOST:$SNAP/opt-homelab/'" \
  --exclude 'data/' \
  --exclude '**/__pycache__/' \
  --exclude 'backup/id_ed25519' \
  --exclude 'gamesbox-ctl/id_ed25519'

# secrets: dashboard env (PVE token + OpenRouter proxy), OpenRouter key, alerts, iRMC
$SSH -o UserKnownHostsFile=/root/.ssh/known_hosts "$USER_AT@$HOST" "mkdir -p '$SNAP/etc'" >/dev/null
for f in /etc/homelab-dashboard.env /etc/homelab-openrouter.env /etc/homelab-alerts.env /etc/homelab-irmc.env; do
  [ -f "$f" ] || continue
  $SSH -o UserKnownHostsFile=/root/.ssh/known_hosts "$USER_AT@$HOST" "cat > '$SNAP/etc/$(basename "$f")' && chmod 600 '$SNAP/etc/$(basename "$f")'" < "$f"
done

# unit files (the bundle has them, but the live copy is what actually runs)
$SSH -o UserKnownHostsFile=/root/.ssh/known_hosts "$USER_AT@$HOST" "mkdir -p '$SNAP/units'" >/dev/null
for u in homelab-dashboard console openrouter-stats wake-api gamesbox-ctl irmc-ctl homelab-alerts homelab-flush homelab-sync homelab-backup jellyfin-scan; do
  for ext in service timer; do
    f="/etc/systemd/system/$u.$ext"
    [ -f "$f" ] || continue
    $SSH -o UserKnownHostsFile=/root/.ssh/known_hosts "$USER_AT@$HOST" "cat > '$SNAP/units/$u.$ext'" < "$f"
  done
done

# a plain-text map of what this box is, for the day you are staring at a fresh SD card
{
  echo "# pi-monitor snapshot $TS"
  echo "hostname: $(hostname)"
  echo "kernel: $(uname -r)  arch: $(uname -m)"
  echo "tailscale: $(tailscale ip -4 2>/dev/null || echo none)"
  echo
  echo "## packages the bundle adds"
  echo "python3 rsync curl cifs-utils ipmitool tailscale"
  echo
  echo "## enabled units"
  systemctl list-unit-files --state=enabled --no-legend --no-pager 2>/dev/null | awk '{print $1}'
  echo
  echo "## listen"
  ss -lntH 2>/dev/null | awk '{print $4}' | sort -u
} > /tmp/pi-monitor.txt
$SSH -o UserKnownHostsFile=/root/.ssh/known_hosts "$USER_AT@$HOST" "cat > '$SNAP/FACTS.txt'" < /tmp/pi-monitor.txt
rm -f /tmp/pi-monitor.txt

# prune old snapshots
$SSH -o UserKnownHostsFile=/root/.ssh/known_hosts "$USER_AT@$HOST" \
  "ls -1dt '$DEST/snapshots'/*/ 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -rf"

SIZE=$($SSH -o UserKnownHostsFile=/root/.ssh/known_hosts "$USER_AT@$HOST" "du -sh '$SNAP' | cut -f1")
say "done — $SIZE in $SNAP (keeping $KEEP)"
