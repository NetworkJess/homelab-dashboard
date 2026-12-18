#!/usr/bin/env python3
"""beszel-metrics — read the Beszel hub's database and serve a small JSON summary.

Why not the Beszel API? It needs a user token and a session. The hub and this
service live in the same CT, so reading its SQLite file read-only is simpler,
needs no credentials, and can never modify the hub's data.

    GET /metrics  -> {"generated": ts, "hosts": [ ... ]}
    GET /health   -> {"ok": true}

Stdlib only. Port 8097.
"""
import json
import os
import subprocess
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = os.environ.get("BESZEL_DB", "/opt/beszel_data/data.db")
PORT = int(os.environ.get("BESZEL_METRICS_PORT", "8097"))
CACHE_SECONDS = int(os.environ.get("BESZEL_METRICS_CACHE", "10"))

_cache = {"ts": 0.0, "body": None}


def read_db():
    con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    hosts = []
    # fetchall first: reusing one cursor for the inner queries would reset the
    # outer iteration and silently return only the first host
    systems = cur.execute(
        "select id, name, host, port, status, updated from systems order by name").fetchall()
    for row in systems:
        hid = row["id"]
        latest = cur.execute(
            "select stats, created from system_stats where system=? order by created desc limit 1",
            (hid,)).fetchone()
        details = cur.execute(
            "select cores, kernel, os_name, memory, cpu from system_details where system=?",
            (hid,)).fetchone()
        info = cur.execute("select info from systems where id=?", (hid,)).fetchone()

        stats = json.loads(latest["stats"]) if latest else {}
        det = dict(details) if details else {}
        inf = json.loads(info["info"]) if info and info["info"] else {}
        net = stats.get("b") or [0, 0]
        hosts.append({
            "name": row["name"],
            "host": row["host"],
            "status": row["status"],
            "age": round(time.time() - _epoch(row["updated"])) if row["updated"] else None,
            "cpu": stats.get("cpu"),
            "mem_pct": stats.get("mp"),
            "disk_pct": stats.get("dp"),
            "mem_used": stats.get("mu"),
            "mem_total": stats.get("m"),
            "disk_used": stats.get("du"),
            "disk_total": stats.get("d"),
            "net_rx": net[0] if isinstance(net, list) and len(net) > 0 else None,
            "net_tx": net[1] if isinstance(net, list) and len(net) > 1 else None,
            "load": stats.get("la") or inf.get("la"),
            "cores": det.get("cores") or inf.get("ct"),
            "uptime": inf.get("u"),
            "kernel": det.get("kernel"),
            "os": det.get("os_name"),
            "cpu_model": det.get("cpu"),
            # inf contains: u=uptime, pu=[updates, security], sv=[services, failed],
            # dt=disk temp, v=agent version
            "updates": {"total": (inf.get("pu") or [0, 0])[0],
                        "security": (inf.get("pu") or [0, 0])[1]} if inf.get("pu") else None,
            "services": {"total": (inf.get("sv") or [0, 0])[0],
                         "failed": (inf.get("sv") or [0, 0])[1]} if inf.get("sv") else None,
            "agent": inf.get("v"),
        })
    con.close()
    return hosts


def _epoch(stamp):
    """PocketBase timestamps look like '2026-12-18 13:33:49.272Z'."""
    try:
        return time.mktime(time.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S")) - time.timezone
    except (ValueError, TypeError):
        return time.time()


def docker_state():
    """Containers on THIS host (the bridge runs on the docker host, CT 104).

    Docker's own CLI over the socket, read-only. Deliberately not per-host
    aggregation yet: when a second docker host appears it gets its own bridge
    and the dashboard merges the two lists.
    """
    try:
        out = subprocess.run(
            ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.State}}\t{{.Status}}\t{{.Image}}"],
            capture_output=True, text=True, timeout=8).stdout
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return {"available": False, "containers": []}
    rows = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        rows.append({"name": parts[0], "state": parts[1], "status": parts[2],
                     "image": parts[3]})
    running = sum(1 for r in rows if r["state"] == "running")
    return {"available": True, "running": running, "total": len(rows),
            "containers": sorted(rows, key=lambda r: (r["state"] != "running", r["name"]))}


def payload():
    now = time.time()
    if _cache["body"] and now - _cache["ts"] < CACHE_SECONDS:
        return _cache["body"]
    try:
        hosts = read_db()
        body = {"generated": now, "hosts": hosts, "docker": docker_state()}
    except Exception as exc:  # noqa: BLE001
        body = {"generated": now, "error": str(exc)[:200], "hosts": []}
    _cache["ts"], _cache["body"] = now, body
    return body


class Handler(BaseHTTPRequestHandler):
    server_version = "beszel-metrics/1.0"

    def _send(self, obj, code=200):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/") or "/"
        if path == "/health":
            return self._send({"ok": True})
        if path in ("/metrics", "/"):
            return self._send(payload())
        return self._send({"error": "not found"}, 404)

    def log_message(self, fmt, *args):
        print("%s %s" % (self.address_string(), fmt % args))


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
