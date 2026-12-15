#!/usr/bin/env python3
"""Homelab dashboard server — stdlib only.

Serves static/ and exposes:
  GET /api/status  -> per-service state, latency, 24h uptime, events, samples
  GET /api/system  -> vitals of the host running this
  GET /health      -> liveness for the dashboard's own registry entry

A background sampler checks every service on a fixed interval, so history keeps
accruing whether or not a browser tab is open. Samples, hourly uptime buckets
and state-change events are persisted to data/metrics.json.

Edit services.json to add/remove tiles; no restart needed (re-read each tick).
"""

import concurrent.futures as futures
import json
import os
import socket
import ssl
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
SERVICES = ROOT / "services.json"
DATA_DIR = ROOT / "data"
METRICS = DATA_DIR / "metrics.json"
PORT = int(os.environ.get("PORT", "8090"))
SAMPLE_INTERVAL = int(os.environ.get("SAMPLE_INTERVAL", "20"))  # seconds
KEEP_SAMPLES = 30       # latency samples per service (~10 min at 20s)
EVENT_KEEP = 60
BUCKET_TTL_H = 26       # hourly uptime buckets kept for 26h

_lock = threading.Lock()
_snapshot = {"ts": 0.0, "payload": None}
_history = {"samples": {}, "buckets": {}, "events": [], "down_since": {}, "last_state": {}}

_ssl_ctx = ssl.create_default_context()
_ssl_ctx.check_hostname = False
_ssl_ctx.verify_mode = ssl.CERT_NONE

ENV_FILE = Path("/etc/homelab-dashboard.env")


def load_env():
    """Read KEY=VALUE secrets from a root-only env file (systemd EnvironmentFile also works)."""
    try:
        for raw in ENV_FILE.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


load_env()
PVE_TOKEN = os.environ.get("PVE_TOKEN", "")
PVE_HOST = os.environ.get("PVE_HOST", "192.168.1.10:8006")
PVE_NODE = os.environ.get("PVE_NODE", "pve")


# ---------- checks ----------

def tcp_check(host, port, timeout=3.0):
    t0 = time.perf_counter()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, int(port)))
        return True, (time.perf_counter() - t0) * 1000, 0
    except OSError:
        return False, (time.perf_counter() - t0) * 1000, 0
    finally:
        s.close()


def http_check(url, expect, timeout=4.0):
    t0 = time.perf_counter()
    req = urllib.request.Request(url, headers={"User-Agent": "homelab-dashboard/2.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx) as r:
            code = r.status
            ms = (time.perf_counter() - t0) * 1000
            ok = code in expect if expect else code < 500
            return ok, ms, code
    except urllib.error.HTTPError as e:
        ms = (time.perf_counter() - t0) * 1000
        return (e.code in expect if expect else e.code < 500), ms, e.code
    except Exception:
        return False, (time.perf_counter() - t0) * 1000, 0


def check(svc):
    c = svc.get("check") or {}
    kind = c.get("kind", "tcp")
    if kind == "http":
        ok, ms, code = http_check(c["url"], c.get("expect"))
    elif kind == "none":
        return {"id": svc["id"], "state": "skip", "ms": 0, "code": 0}
    else:
        ok, ms, code = tcp_check(svc["host"], c.get("port", 80))
    return {"id": svc["id"], "state": "up" if ok else "down", "ms": round(ms, 1), "code": code}


# ---------- history ----------

def load_history():
    try:
        raw = json.loads(METRICS.read_text())
        for k in ("samples", "buckets", "events", "down_since", "last_state", "pve"):
            if k in raw:
                _history[k] = raw[k]
    except (OSError, ValueError):
        pass


def save_history():
    DATA_DIR.mkdir(exist_ok=True)
    tmp = METRICS.with_suffix(".tmp")
    tmp.write_text(json.dumps(_history))
    os.replace(tmp, METRICS)


def record(ts, services):
    """Fold one round of check results into the history. Caller holds _lock."""
    hour = int(ts // 3600)
    cutoff_hour = hour - BUCKET_TTL_H
    for s in services:
        sid = s["id"]
        if s["state"] == "skip":
            continue
        samples = _history["samples"].setdefault(sid, [])
        samples.append(s["ms"] if s["state"] == "up" else None)
        del samples[:-KEEP_SAMPLES]

        buckets = _history["buckets"].setdefault(sid, {})
        b = buckets.setdefault(str(hour), [0, 0])
        b[1] += 1
        if s["state"] == "up":
            b[0] += 1
        for h in [k for k in buckets if int(k) < cutoff_hour]:
            del buckets[h]

        prev = _history["last_state"].get(sid)
        if s["state"] == "down" and prev != "down":
            _history["down_since"][sid] = ts
            _history["events"].append({"ts": ts, "id": sid, "name": s["name"], "type": "down"})
        elif s["state"] == "up" and prev == "down":
            since = _history["down_since"].pop(sid, None)
            _history["events"].append(
                {"ts": ts, "id": sid, "name": s["name"], "type": "up",
                 "after": round(ts - since, 1) if since else None}
            )
        _history["last_state"][sid] = s["state"]
    del _history["events"][:-EVENT_KEEP]


def uptime_pct(sid):
    buckets = _history["buckets"].get(sid, {})
    up = sum(v[0] for v in buckets.values())
    total = sum(v[1] for v in buckets.values())
    if not total:
        return None
    return round(100.0 * up / total, 1)


def hourly_series(sid, ts, hours=24):
    """Per-hour availability for the last `hours` buckets, oldest first.
    Each entry is 0-100, or None when there is no data for that hour."""
    buckets = _history["buckets"].get(sid, {})
    h_now = int(ts // 3600)
    out = []
    for h in range(h_now - hours + 1, h_now + 1):
        b = buckets.get(str(h))
        out.append(None if not b or not b[1] else round(100.0 * b[0] / b[1]))
    return out


# ---------- proxmox ----------

def pve_get(path, timeout=4.0):
    req = urllib.request.Request(
        f"https://{PVE_HOST}/api2/json{path}",
        headers={"Authorization": "PVEAPIToken=" + PVE_TOKEN, "User-Agent": "homelab-dashboard/3.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx) as r:
        return json.load(r).get("data", [])


def read_proxmox():
    """Node + guest vitals via the read-only API token. Never raises."""
    if not PVE_TOKEN:
        return None
    try:
        nodes = pve_get("/nodes")
        node = next((n for n in nodes if n.get("node") == PVE_NODE), nodes[0] if nodes else None)
        if not node:
            return {"error": "no node visible to token"}
        guests = []
        for kind in ("lxc", "qemu"):
            try:
                items = pve_get(f"/nodes/{node['node']}/{kind}")
            except Exception:
                items = []
            for g in items:
                guests.append({
                    "vmid": g.get("vmid"), "name": g.get("name") or f"{kind}-{g.get('vmid')}", "kind": kind,
                    "status": g.get("status", "unknown"), "cpus": g.get("cpus") or 0,
                    "cpu": round((g.get("cpu") or 0) * 100, 1), "mem": g.get("mem") or 0,
                    "maxmem": g.get("maxmem") or 0, "uptime": g.get("uptime") or 0,
                })
        guests.sort(key=lambda x: x["vmid"] or 0)
        return {
            "node": {
                "name": node.get("node"), "status": node.get("status", "unknown"),
                "cpu": round((node.get("cpu") or 0) * 100, 1), "cpus": node.get("maxcpu") or 0,
                "mem": node.get("mem") or 0, "maxmem": node.get("maxmem") or 0,
                "disk": node.get("disk") or 0, "maxdisk": node.get("maxdisk") or 0,
                "uptime": node.get("uptime") or 0,
            },
            "guests": guests,
        }
    except Exception as e:
        return {"error": str(e)}


# ---------- sampling ----------

def build_status():
    cfg = json.loads(SERVICES.read_text())
    svcs = [s for s in cfg.get("services", []) if s.get("enabled", True)]
    with futures.ThreadPoolExecutor(max_workers=16) as ex:
        results = list(ex.map(check, svcs))
    by_id = {r["id"]: r for r in results}
    out = []
    for s in svcs:
        r = by_id[s["id"]]
        r.update({k: s.get(k) for k in ("name", "desc", "group", "host", "url")})
        out.append(r)

    ts = time.time()
    with _lock:
        record(ts, out)
        save_history()
        for r in out:
            sid = r["id"]
            r["samples"] = list(_history["samples"].get(sid, []))
            r["uptime"] = uptime_pct(sid)
            r["hours"] = hourly_series(sid, ts)
            r["down_since"] = _history["down_since"].get(sid)
            vals = [v for v in r["samples"] if v is not None]
            r["avg_ms"] = round(sum(vals) / len(vals), 1) if vals else None
        events = list(_history["events"][-12:])
    # Proxmox is a network call: keep it outside the lock so /api/status never
    # waits on it. History of node CPU is kept for the dashboard's sparkline.
    px = read_proxmox()
    if px and "node" in px:
        node = px["node"]
        with _lock:
            hist = _history.setdefault("pve", [])
            hist.append({
                "ts": ts,
                "cpu": node["cpu"],
                "mem": round(100.0 * node["mem"] / node["maxmem"], 1) if node["maxmem"] else 0,
            })
            del hist[:-60]
            px["history"] = [h["cpu"] for h in hist]
    up = sum(1 for r in out if r["state"] == "up")
    return {
        "ts": ts,
        "site": cfg.get("site", {}),
        "groups": cfg.get("groups", []),
        "services": out,
        "summary": {"up": up, "total": len(out)},
        "events": events,
        "proxmox": px,
        "sampler": {"interval": SAMPLE_INTERVAL, "samples_per_service": KEEP_SAMPLES},
    }


def sampler_loop():
    while True:
        started = time.time()
        try:
            payload = build_status()
            with _lock:
                _snapshot["ts"] = time.time()
                _snapshot["payload"] = payload
        except Exception as e:  # keep sampling across transient failures
            print("sampler error:", repr(e), flush=True)
        time.sleep(max(1.0, SAMPLE_INTERVAL - (time.time() - started)))


def current_status():
    with _lock:
        if _snapshot["payload"] and time.time() - _snapshot["ts"] < SAMPLE_INTERVAL * 3:
            return _snapshot["payload"]
    payload = build_status()
    with _lock:
        _snapshot["ts"] = time.time()
        _snapshot["payload"] = payload
    return payload


# ---------- system vitals ----------

def read_system():
    def one(path):
        try:
            return Path(path).read_text().strip()
        except OSError:
            return ""

    def mem():
        info = {}
        for line in one("/proc/meminfo").splitlines():
            k, _, v = line.partition(":")
            info[k] = int(v.split()[0]) * 1024
        total = info.get("MemTotal", 0)
        return {"used": total - info.get("MemAvailable", 0), "total": total}

    du = os.statvfs("/")
    disk = {"used": (du.f_blocks - du.f_bfree) * du.f_frsize, "total": du.f_blocks * du.f_frsize}
    try:
        up = float(one("/proc/uptime").split()[0])
    except (ValueError, IndexError):
        up = 0
    return {
        "host": socket.gethostname(),
        "uptime_s": up,
        "load": [round(x, 2) for x in os.getloadavg()],
        "mem": mem(),
        "disk": disk,
        "cpu_count": os.cpu_count(),
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(STATIC), **kw)

    def log_message(self, fmt, *args):
        # args[0] can be an HTTPStatus (send_error -> log_error), not a str
        if "/api/" not in str(args[0] if args else ""):
            super().log_message(fmt, *args)

    def _json(self, payload, code=200):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/status":
            return self._json(current_status())
        if path == "/api/system":
            return self._json(read_system())
        if path == "/health":
            return self._json({"ok": True})
        return super().do_GET()

    def end_headers(self):
        if self.path.startswith("/api/"):
            self.send_header("Access-Control-Allow-Origin", "*")
        else:
            # Static files must be revalidated every time. Without this, browsers
            # heuristically cache old app.js/styles.css and pair them with a new
            # index.html -> a broken page that looks like a site bug.
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()


if __name__ == "__main__":
    load_history()
    threading.Thread(target=sampler_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"homelab dashboard on http://0.0.0.0:{PORT} (sample every {SAMPLE_INTERVAL}s)", flush=True)
    srv.serve_forever()
