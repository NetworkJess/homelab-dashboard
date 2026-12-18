#!/usr/bin/env bash
# provision.sh — turn a fresh Raspberry Pi OS Lite (64-bit) into the homelab monitor.
#
#   dashboard :8090 · console :8091 · openrouter-stats :8787 · wake relay :8792 · alerts
#
# Idempotent: rerun it any time (it is also the "update" path).
#   sudo ./provision.sh
#
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX=/opt/homelab
STATE=/var/lib/homelab-dashboard
SMB_HOST="${SMB_HOST:-192.168.1.120}"
SMB_SHARE="${SMB_SHARE:-homelab}"
SMB_MOUNT=/mnt/homelab
SMB_CRED=/etc/homelab-smb.cred

say() { printf '\n\033[1;35m==\033[0m \033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m  !!\033[0m %s\n' "$*"; }

[ "$(id -u)" -eq 0 ] || { echo "run as root:  sudo $0"; exit 1; }
[ -d "$HERE/payload" ] || { echo "payload/ missing — run from the extracted bundle"; exit 1; }

say "packages"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 rsync curl cifs-utils >/dev/null

say "service user and tree"
id homelab >/dev/null 2>&1 || useradd --system --home "$PREFIX" --shell /usr/sbin/nologin homelab
install -d -o homelab -g homelab "$PREFIX"
rsync -a --delete --exclude 'data/' --exclude '__pycache__/' "$HERE/payload/" "$PREFIX/"
install -d -o homelab -g homelab "$PREFIX/dashboard/data" "$STATE/data"
# services write little state files next to their code (alerts keeps state.json in
# its own dir) — without this they fail with PermissionError on a fresh install
chown -R homelab:homelab "$PREFIX"
install -d "$PREFIX/bin"
install -m 755 "$HERE"/bin/*.sh "$PREFIX/bin/"

say "metrics on tmpfs (spares the SD card), flushed to disk every 30 min"
if ! grep -q "homelab-dashboard/data" /etc/fstab; then
  echo "tmpfs $PREFIX/dashboard/data tmpfs nodev,nosuid,size=32M,mode=0755 0 0" >> /etc/fstab
fi
mountpoint -q "$PREFIX/dashboard/data" || mount "$PREFIX/dashboard/data"
chown homelab:homelab "$PREFIX/dashboard/data"
if [ ! -s "$PREFIX/dashboard/data/metrics.json" ] && [ -s "$STATE/data/metrics.json" ]; then
  cp -f "$STATE/data/metrics.json" "$PREFIX/dashboard/data/metrics.json"
fi

say "secrets"
if [ -d "$HERE/secrets" ]; then
  install -m 600 -o root -g root "$HERE"/secrets/*.env /etc/ 2>/dev/null || true
  echo "  copied from bundle/secrets/"
fi
for f in /etc/homelab-dashboard.env /etc/homelab-openrouter.env /etc/homelab-alerts.env; do
  if [ -f "$f" ]; then
    echo "  $f present ($(stat -c '%a' "$f"))"
  else
    install -m 600 /dev/null "$f"
    warn "$f is empty — copy the real one over (see README §3)"
  fi
done

say "read-only SMB mount of the share (optional convenience, never required)"
if [ -f "$SMB_CRED" ]; then
  install -d "$SMB_MOUNT"
  if ! grep -q "$SMB_MOUNT cifs" /etc/fstab; then
    echo "//$SMB_HOST/$SMB_SHARE $SMB_MOUNT cifs ro,nofail,vers=3.0,credentials=$SMB_CRED,uid=root,gid=root,file_mode=0644,dir_mode=0755 0 0" >> /etc/fstab
  fi
  mountpoint -q "$SMB_MOUNT" || mount "$SMB_MOUNT" || warn "mount failed — sync timer will just skip"
else
  warn "$SMB_CRED missing — no SMB sync (the Pi works fine without it)"
fi

say "systemd units"
install -m 644 "$HERE"/systemd/*.service "$HERE"/systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now homelab-dashboard.service console.service openrouter-stats.service wake-api.service gamesbox-ctl.service irmc-ctl.service sshterm.service
systemctl enable --now homelab-alerts.timer homelab-flush.timer homelab-backup.timer
if [ -f "$SMB_CRED" ]; then systemctl enable --now homelab-sync.timer; fi

say "gamesbox control key (dashboard wake/power buttons)"
KEYDIR="$PREFIX/gamesbox-ctl"
install -d -o homelab -g homelab "$KEYDIR"
if [ ! -f "$KEYDIR/id_ed25519" ]; then
  ssh-keygen -q -t ed25519 -N "" -C "gamesbox-ctl@pi-monitor" -f "$KEYDIR/id_ed25519"
  chown homelab:homelab "$KEYDIR"/id_ed25519*
fi
echo "  add this line to ~/.ssh/authorized_keys on gamesbox:"
sed 's/^/    /' "$KEYDIR/id_ed25519.pub"

say "web ssh terminal (gotty) for the Access section"
if ! command -v gotty >/dev/null 2>&1; then
  case "$(uname -m)" in
    aarch64|arm64) GOTTY_ARCH=arm64 ;;
    armv7l)        GOTTY_ARCH=armv6 ;;
    x86_64)        GOTTY_ARCH=amd64 ;;
    *)             GOTTY_ARCH=amd64 ;;
  esac
  curl -fsSL "https://github.com/sorenisanerd/gotty/releases/download/v1.5.0/gotty_v1.5.0_linux_${GOTTY_ARCH}.tar.gz" \
    | tar xz -C /usr/local/bin gotty && chmod 755 /usr/local/bin/gotty
fi
install -d "$PREFIX/sshterm"
[ -f "$PREFIX/sshterm/ssh-allow.sh" ] || install -m 755 "$HERE/sshterm/ssh-allow.sh" "$PREFIX/sshterm/ssh-allow.sh"
# the allowlist is generated from the registry: devices with an "ssh" user get in
python3 - "$PREFIX" <<'PY'
import json, pathlib, sys
prefix = pathlib.Path(sys.argv[1])
svc = json.loads((prefix / "dashboard" / "services.json").read_text())
rows = svc.get("services", svc) if isinstance(svc, dict) else svc
lines = sorted({f"{s['ssh']}@{s['host'].split(':')[0]}" for s in rows
                if s.get("kind") == "device" and s.get("ssh") and s.get("host")})
(prefix / "sshterm" / "allow").write_text("\n".join(lines) + "\n")
print("  allowlist:", ", ".join(lines))
PY
if [ ! -f /etc/homelab-sshterm.env ]; then
  PW="$(openssl rand -base64 12)"
  umask 077
  printf 'SSHTERM_USER=admin\nSSHTERM_PASS=%s\n' "$PW" > /etc/homelab-sshterm.env
  umask 022
  echo "  generated /etc/homelab-sshterm.env (read it: sudo cat /etc/homelab-sshterm.env)"
fi
chmod 600 /etc/homelab-sshterm.env
chown -R homelab:homelab "$PREFIX/sshterm"

say "backup key (nightly snapshot of /opt/homelab + secrets to the share)"
install -d -o root -g root -m 700 "$PREFIX/backup"
if [ ! -f "$PREFIX/backup/id_ed25519" ]; then
  ssh-keygen -q -t ed25519 -N "" -C "pi-backup@$(hostname)" -f "$PREFIX/backup/id_ed25519"
fi
echo "  append this to root@192.168.1.120:~/.ssh/authorized_keys:"
sed 's/^/    /' "$PREFIX/backup/id_ed25519.pub"

say "private overlays on the local dashboard copy (never in the shared repo)"
for ov in "$PREFIX/openrouter-stats/dashboard-overlay/apply.sh" "$PREFIX/overlays/gamesbox/apply.sh" "$PREFIX/irmc/apply.sh"; do
  if [ -f "$ov" ]; then bash "$ov" "$PREFIX/dashboard" || warn "$ov failed"; else warn "missing $ov"; fi
done

say "smoke test"
sleep 3
for u in 8090/api/status 8091/health 8787/api/metrics 8792/health; do
  code=$(curl -s -o /dev/null -m 8 -w '%{http_code}' "http://127.0.0.1:$u" || true)
  printf '  %-24s %s\n' "$u" "$code"
done

IP=$(hostname -I | awk '{print $1}')
cat <<EOF

\033[1;35m==\033[0m done. dashboard: http://${IP}:8090

  next:
    1. fill /etc/homelab-dashboard.env, /etc/homelab-openrouter.env, /etc/homelab-alerts.env
       then: systemctl restart homelab-dashboard openrouter-stats
    2. point the registry row at this host:  sudo $PREFIX/bin/set-host.sh ${IP}
    3. stop the old copy on .120 once this one looks right (see README §4)

EOF
