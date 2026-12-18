#!/usr/bin/env bash
# Keep /opt/homelab/dashboard in step with DevEnv/dashboard on the SMB share.
# The share is mounted read-only and is NEVER required: if it is missing this
# exits quietly and the Pi keeps running its last good copy.
#
# Change detection is a signature of the *share's* files, not a diff against the
# local copy — the local copy legitimately holds overlay-injected artefacts
# (static/or-openrouter.js + the script tag in index.html), so diffing the two
# trees would report "changed" forever and restart the dashboard every 5 minutes.
set -eu
SRC=/mnt/homelab/DevEnv/dashboard
DST=/opt/homelab/dashboard
OVERLAY_OR=/opt/homelab/openrouter-stats/dashboard-overlay/apply.sh
OVERLAY_GB=/opt/homelab/overlays/gamesbox/apply.sh
OVERLAY_IRMC=/opt/homelab/irmc/apply.sh
SIGFILE=/var/lib/homelab-dashboard/share.sig

[ -d "$SRC" ] || { echo "share not mounted — keeping local copy"; exit 0; }

SIG=$(cd "$SRC" \
  && find . -type f -not -path './data/*' -not -path '*/__pycache__/*' -not -name '*.tmp' -print0 \
  | sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)

if [ -f "$SIGFILE" ] && [ "$(cat "$SIGFILE" 2>/dev/null)" = "$SIG" ]; then
  echo "$(date -Is) no change ($SIG)"
  exit 0
fi

rsync -a --delete --exclude 'data/' --exclude '__pycache__/' "$SRC/" "$DST/"
chown -R homelab:homelab "$DST"
# private overlays are not in the shared repo — re-apply after every sync
for ov in "$OVERLAY_OR" "$OVERLAY_GB" "$OVERLAY_IRMC"; do
  [ -x "$ov" ] && "$ov" "$DST" >/dev/null
  [ -f "$ov" ] && [ ! -x "$ov" ] && bash "$ov" "$DST" >/dev/null
 done
printf '%s\n' "$SIG" > "$SIGFILE"
systemctl try-restart homelab-dashboard.service
echo "$(date -Is) synced from share ($SIG) — dashboard restarted"
