#!/bin/sh
# deadman.sh — runs ON THE ROUTER (GL.iNet/OpenWrt), from cron.
#
# Why here: the router is the one box that is always on and is a separate
# failure domain from the Pi. The Pi's own alerts cannot tell you the Pi died.
#
# Behaviour: poll the dashboard's /health every run. Push ONE ntfy message when
# it stops answering, and one when it comes back — no 5-minute spam.
#
# Install:
#   1. put this at /root/deadman.sh on the router, chmod +x
#   2. set NTFY_TOPIC below (same topic as /etc/homelab-alerts.env on the Pi)
#   3. Scheduled Tasks (LuCI: System -> Scheduled Tasks) add:
#        */5 * * * * /root/deadman.sh
# BusyBox cron gives almost no environment: set PATH explicitly or `curl` may not
# be found. LOG makes "did cron even run?" answerable without guessing.
PATH=/usr/sbin:/usr/bin:/sbin:/bin
LOG=/tmp/deadman.log
NTFY_TOPIC="PASTE_TOPIC_HERE"
NTFY_SERVER="https://ntfy.sh"
TARGET="http://192.168.1.50:8090/health"
FLAG="/tmp/pi-monitor-down"
log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

up() { curl -fsS -m 8 "$TARGET" >/dev/null 2>&1; }
if up; then
  log "healthy"
  if [ -f "$FLAG" ]; then
    rm -f "$FLAG"
    curl -fsS -m 8 -H "Title: homelab: pi-monitor back" -H "Priority: 3" \
         -H "Tags: white_check_mark" -d "The Pi answered again — dashboard, alerts and timers are running." \
         "$NTFY_SERVER/$NTFY_TOPIC" >/dev/null 2>&1
  fi
else
  log "UNHEALTHY (no answer from $TARGET)"
  if [ ! -f "$FLAG" ]; then
    touch "$FLAG"
    curl -fsS -m 8 -H "Title: homelab: pi-monitor DOWN" -H "Priority: 5" \
         -H "Tags: rotating_light" -d "The Pi stopped answering at $(date -u '+%Y-%m-%d %H:%M UTC'). Dashboard, alerts and backups are down with it." \
         "$NTFY_SERVER/$NTFY_TOPIC" >/dev/null 2>&1
  fi
fi
