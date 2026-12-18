#!/usr/bin/env bash
# Point the dashboard's own registry row (and its menu link) at this host.
#   usage: set-host.sh 192.168.1.50
set -eu
IP="${1:?usage: set-host.sh <ip>}"
python3 - "$IP" <<'PY'
import json, sys
ip = sys.argv[1]
p = "/opt/homelab/dashboard/services.json"
d = json.load(open(p))
for s in d["services"]:
    if s.get("id") == "dashboard":
        s["host"] = f"{ip}:8090"
        s["url"] = f"http://{ip}:8090"
        chk = s.get("check") or {}
        if chk.get("kind") == "http":
            chk["url"] = f"http://{ip}:8090/api/status"
json.dump(d, open(p, "w"), indent=2)
print("dashboard row ->", ip)
PY
systemctl try-restart homelab-dashboard.service
