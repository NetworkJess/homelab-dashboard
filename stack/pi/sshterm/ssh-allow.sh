#!/usr/bin/env bash
# ssh-allow.sh — the only thing gotty is allowed to run.
# One argument: "user@host". Anything not in the allowlist is refused, so
# --permit-arguments cannot be turned into a shell on the Pi.
set -eu
ARG="${1:-}"
ALLOW=/opt/homelab/sshterm/allow
AUDIT=/var/lib/homelab-dashboard/actions.log

audit() {   # audit <ok> <detail>
  printf '{"ts": %s, "action": "sshterm.open", "detail": "%s", "ok": %s}\n' \
    "$(date +%s)" "$(printf '%s' "$2" | tr -d '"\\')" "$1" >> "$AUDIT" 2>/dev/null || true
}

[ -n "$ARG" ] || { echo "usage: <user@host>"; exit 2; }
case "$ARG" in
  *[!A-Za-z0-9@._-]*) audit false "refused bad characters: $ARG"; echo "refused: bad characters"; exit 2 ;;
esac
grep -qxF "$ARG" "$ALLOW" || { audit false "refused not in allowlist: $ARG"; echo "refused: $ARG is not in the allowlist"; exit 2; }
audit true "terminal to $ARG"
exec ssh -o StrictHostKeyChecking=accept-new -o ConnectTimeout=8 "$ARG"
