#!/usr/bin/env bash
# Copy the dashboard's tmpfs metrics back and forth to disk.
# tmpfs keeps the 20-second sampler off the SD card; this keeps history across reboots.
set -eu
SRC=/opt/homelab/dashboard/data
DST=/var/lib/homelab-dashboard/data
mkdir -p "$SRC" "$DST"
if [ ! -s "$SRC/metrics.json" ] && [ -s "$DST/metrics.json" ]; then
  cp -f "$DST/metrics.json" "$SRC/metrics.json"
fi
if [ -s "$SRC/metrics.json" ]; then
  cp -f "$SRC/metrics.json" "$DST/metrics.json.tmp"
  mv -f "$DST/metrics.json.tmp" "$DST/metrics.json"
fi
