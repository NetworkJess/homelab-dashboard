#!/usr/bin/env python3
"""labaudit — one append-only JSON line per dashboard-initiated action.

Shared by the small control daemons (irmc-ctl, gamesbox-ctl) so the dashboard's
ACTIONS rail is a truthful history no matter who pulled the trigger.
"""
import json
import os
import time

LOG = os.environ.get("AUDIT_FILE", "/var/lib/homelab-dashboard/actions.log")


def audit(action, detail="", ok=True, **extra):
    rec = {"ts": time.time(), "action": action, "detail": detail, "ok": bool(ok)}
    rec.update(extra)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        os.chmod(LOG, 0o644)
    except OSError:
        return False
    return True
