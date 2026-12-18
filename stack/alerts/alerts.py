#!/usr/bin/env python3
"""homelab alerts — push notifications for the dashboard's event log and Proxmox guests.

Runs as a oneshot systemd timer (every 20s). Reads:
  - the dashboard's sampler history  (runtime/dashboard/data/metrics.json): state-change events
  - Proxmox via the read-only API token: guest stop/start, node memory/disk thresholds
Sends anything new to ntfy (https://ntfy.sh/<topic> or a self-hosted server).

State (which events were already notified, last guest states, threshold flags) is kept
in runtime/alerts/state.json so a restart never re-sends old alerts.

Usage:
  alerts.py            normal run (called by the timer)
  alerts.py --test     send one test notification and exit
  alerts.py --dry-run  print what would be sent, send nothing
"""
import json
import os
import ssl
import sys
import time
import urllib.request
from pathlib import Path

ENV_FILES = [Path("/etc/homelab-alerts.env"), Path("/etc/homelab-dashboard.env")]


def load_env():
    for f in ENV_FILES:
        try:
            for raw in f.read_text().splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        except OSError:
            pass


load_env()

# Defaults are relative to this file so the service works wherever it is
# installed (it moved from /workspace on the LXC to /opt/homelab on the Pi —
# an absolute default like /workspace/runtime/alerts silently failed there).
HERE = Path(__file__).resolve().parent
DASH = HERE.parent / "dashboard"
METRICS = Path(os.environ.get("ALERTS_METRICS", DASH / "data" / "metrics.json"))
STATE_FILE = Path(os.environ.get("ALERTS_STATE", HERE / "state.json"))
SERVICES_FILE = Path(os.environ.get("ALERTS_SERVICES", DASH / "services.json"))


def quiet_service_ids():
    """Services flagged "quiet": true in services.json never page (e.g. the TV box,
    which sleeps when idle and so looks "down" every night). Events are still recorded."""
    try:
        data = json.loads(SERVICES_FILE.read_text())
        return {s.get("id") for s in data.get("services", []) if s.get("quiet")}
    except (OSError, ValueError):
        return set()
NTFY_SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")
NTFY_TOKEN = os.environ.get("NTFY_TOKEN", "")
PVE_TOKEN = os.environ.get("PVE_TOKEN", "")
PVE_HOST = os.environ.get("PVE_HOST", "192.168.1.10:8006")
PVE_NODE = os.environ.get("PVE_NODE", "pve-main")
MEM_LIMIT = float(os.environ.get("ALERT_MEM_PCT", "90"))
DISK_LIMIT = float(os.environ.get("ALERT_DISK_PCT", "90"))
DRY = "--dry-run" in sys.argv
SSL = ssl.create_default_context()
SSL.check_hostname = False
SSL.verify_mode = ssl.CERT_NONE


# ---------- delivery ----------

def notify(title, message, priority=3, tags="warning"):
    if DRY:
        print(f"[dry-run] {title}: {message}")
        return True
    if not NTFY_TOPIC:
        print("NTFY_TOPIC is not set — nothing sent", file=sys.stderr)
        return False
    req = urllib.request.Request(
        f"{NTFY_SERVER}/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers={
            "Title": title,
            "Priority": str(priority),
            "Tags": tags,
            "Content-Type": "text/plain; charset=utf-8",
            **({"Authorization": f"Bearer {NTFY_TOKEN}"} if NTFY_TOKEN else {}),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status == 200
    except Exception as e:
        print(f"ntfy send failed: {e!r}", file=sys.stderr)
        return False


# ---------- state ----------

def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(st):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    os.replace(tmp, STATE_FILE)


def fmt_duration(sec):
    sec = int(round(sec or 0))
    if sec >= 3600:
        return f"{sec // 3600}h {(sec % 3600) // 60}m"
    if sec >= 60:
        return f"{sec // 60}m {sec % 60}s"
    return f"{sec}s"


def fmt_ts(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts))


# ---------- checks ----------

def pve_get(path, timeout=5.0):
    req = urllib.request.Request(
        f"https://{PVE_HOST}/api2/json{path}",
        headers={"Authorization": "PVEAPIToken=" + PVE_TOKEN, "User-Agent": "homelab-alerts/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout, context=SSL) as r:
        return json.load(r).get("data", [])


def read_proxmox():
    if not PVE_TOKEN:
        return None
    try:
        nodes = pve_get("/nodes")
        node = next((n for n in nodes if n.get("node") == PVE_NODE), nodes[0] if nodes else None)
        if not node:
            return None
        guests = []
        for kind in ("lxc", "qemu"):
            try:
                guests += pve_get(f"/nodes/{node['node']}/{kind}")
            except Exception:
                pass
        return {"node": node, "guests": guests}
    except Exception as e:
        print(f"proxmox read failed: {e!r}", file=sys.stderr)
        return None


def main():
    first_run = not STATE_FILE.exists()
    st = load_state()
    seen = set(st.get("seen_events", []))
    guest_states = st.get("guests", {})
    flags = st.get("flags", {})
    # (pve_misses / pve_down live in the same state dict, read below)
    sent = 0
    now = time.time()

    # ---- 1. service events from the dashboard's metrics.json ----
    try:
        metrics = json.loads(METRICS.read_text())
    except (OSError, ValueError) as e:
        metrics = {}
        print(f"metrics not readable: {e!r}", file=sys.stderr)

    events = metrics.get("events", [])
    quiet = quiet_service_ids()
    for ev in events:
        key = f"{ev['ts']:.3f}|{ev['id']}|{ev['type']}"
        if key in seen:
            continue
        seen.add(key)
        if first_run:
            continue  # don't replay history on the alerting service's first boot
        if ev.get("id") in quiet:
            continue  # sleeps when idle — not a fault, don't page
        name = ev.get("name") or ev["id"]
        if ev["type"] == "down":
            ok = notify(f"homelab: {name} DOWN", f"{name} stopped answering at {fmt_ts(ev['ts'])}", priority=4, tags="rotating_light")
        else:
            detail = f"back after {fmt_duration(ev.get('after'))}" if ev.get("after") is not None else "back up"
            ok = notify(f"homelab: {name} UP", f"{name} recovered at {fmt_ts(ev['ts'])} ({detail})", priority=3, tags="white_check_mark")
        sent += 1 if ok else 0

    # ---- 2. Proxmox guests + node thresholds ----
    px = read_proxmox()
    # The host itself: if the API stops answering, that is the alert that matters
    # most (a hung pve-main silently takes every guest with it). Tracked with two
    # consecutive misses so one slow poll doesn't page.
    misses = int(st.get("pve_misses") or 0)
    pve_down = bool(st.get("pve_down"))
    if not px:
        misses += 1
        if misses >= 2 and not pve_down and PVE_TOKEN:
            pve_down = True
            ok = notify("homelab: pve-main UNREACHABLE",
                        f"Proxmox API stopped answering — the whole lab is down with it. "
                        f"Last check {fmt_ts(now)}.", priority=5, tags="rotating_light")
            sent += 1 if ok else 0
            print(f"pve-main unreachable alert (misses={misses})", file=sys.stderr, flush=True)
    else:
        misses = 0
        if pve_down:
            pve_down = False
            ok = notify("homelab: pve-main answering again",
                        f"Proxmox API is back ({fmt_ts(now)}).", priority=3, tags="white_check_mark")
            sent += 1 if ok else 0
    if px:
        node = px["node"]
        for g in px["guests"]:
            gid = str(g.get("vmid"))
            name = g.get("name") or f"{g.get('type', 'guest')}-{gid}"
            cur = g.get("status", "unknown")
            prev = guest_states.get(gid)
            guest_states[gid] = cur
            if first_run or prev is None or prev == cur:
                continue
            if cur != "running":
                ok = notify(f"homelab: {name} {cur}", f"Guest {name} ({g.get('type', '')} {gid}) is now {cur}", priority=4, tags="rotating_light")
                sent += 1 if ok else 0
            elif prev != "running":
                ok = notify(f"homelab: {name} running", f"Guest {name} ({g.get('type', '')} {gid}) is back up", priority=3, tags="white_check_mark")
                sent += 1 if ok else 0

        for what, used, total, limit, label, tag in (
            ("mem", node.get("mem", 0), node.get("maxmem", 0), MEM_LIMIT, "node memory", "floppy_disk"),
            ("disk", node.get("disk", 0), node.get("maxdisk", 0), DISK_LIMIT, "node disk", "floppy_disk"),
        ):
            if not total:
                continue
            pct = 100.0 * used / total
            if pct >= limit and not flags.get(what):
                flags[what] = True
                ok = notify(f"homelab: {label} at {pct:.0f}%", f"{PVE_NODE} {label} is at {pct:.0f}% ({used / 2**30:.1f}G / {total / 2**30:.1f}G)", priority=3, tags=tag)
                sent += 1 if ok else 0
            elif pct < limit - 5:
                flags[what] = False

    # keep the seen list bounded
    seen_list = list(seen)[-300:]
    save_state({"seen_events": seen_list, "guests": guest_states, "flags": flags,
                "pve_misses": misses, "pve_down": pve_down})
    if not DRY:
        print(f"alerts check: {sent} sent, {len(seen_list)} events remembered", flush=True)


if __name__ == "__main__":
    if "--test" in sys.argv:
        ok = notify("homelab: test alert", "Alerts are wired up — this is a test from dev-homelab.", priority=3, tags="bell")
        print("test notification sent" if ok else "test notification FAILED")
        sys.exit(0 if ok else 1)
    main()
