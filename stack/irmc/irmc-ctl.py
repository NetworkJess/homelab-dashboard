#!/usr/bin/env python3
"""Power control for pve-main through the iRMC (Fujitsu S3), for the dashboard.

    GET /health  -> {"ok": true, "configured": bool}
    GET /status  -> {"power": "on"|"off"|"unknown", "raw": "..."}
    GET /on      -> chassis power on
    GET /off     -> graceful ACPI shutdown   (add ?hard=1 for a hard power off)
    GET /cycle   -> power cycle (hard reset)

The iRMC S3 is too old for Redfish and its web stack only speaks retired TLS, so
IPMI over LAN (RMCP+, UDP 623) is the working path: `ipmitool -I lanplus`.

The password is passed through the environment (`-E` reads IPMI_PASSWORD) so it
never appears in the process list. Credentials live in /etc/homelab-irmc.env:

    IRMC_HOST=192.168.1.179
    IRMC_USER=admin
    IRMC_PASS=...

This is the single most destructive control in the lab — it can take the whole
hypervisor down — so it only ever runs one of four fixed ipmitool verbs and the
UI double-confirms.

Stdlib only.
"""
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("IRMC_CTL_PORT", "8795"))
HOST = os.environ.get("IRMC_HOST", "192.168.1.179")
USER = os.environ.get("IRMC_USER", "")
PASS = os.environ.get("IRMC_PASS", "")
IFACE = os.environ.get("IRMC_IFACE", "lanplus")
TIMEOUT = int(os.environ.get("IRMC_TIMEOUT", "12"))


def run_ipmi(args, timeout=TIMEOUT):
    """Run ipmitool with the password supplied through IPMI_PASSWORD (-E)."""
    cmd = ["ipmitool", "-I", IFACE, "-H", HOST, "-U", USER, "-E"] + list(args)
    env = dict(os.environ, IPMI_PASSWORD=PASS)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        return p.returncode, (p.stdout or "").strip(), (p.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return 124, "", "ipmitool timed out"
    except Exception as exc:  # noqa: BLE001
        return 1, "", str(exc)


def status():
    code, out, err = run_ipmi(["chassis", "power", "status"])
    if code != 0:
        return {"power": "unknown", "raw": err or out or "no answer"}
    low = out.lower()
    power = "on" if "is on" in low else "off" if "is off" in low else "unknown"
    return {"power": power, "raw": out}


def _audit(action, detail, ok, **extra):
    try:
        sys.path.insert(0, "/opt/homelab/bin")
        from labaudit import audit
        audit(action, detail, ok, **extra)
    except Exception:  # noqa: BLE001 — never let logging break power control
        pass


def fire(args, label=""):
    """Answer the HTTP request first, then act — the box may vanish mid-call."""
    def _go():
        code, out, err = run_ipmi(args, timeout=40)
        _audit("irmc." + (label or " ".join(args)), "pve-main power", code == 0,
               exit=code, out=(out or err)[:200])
    threading.Timer(1.2, _go).start()


class Handler(BaseHTTPRequestHandler):
    server_version = "irmc-ctl/1.0"

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)

        if path == "/health":
            return self._json({"ok": True, "host": HOST, "configured": bool(USER and PASS)})
        if not (USER and PASS):
            return self._json({"error": "no credentials", "hint": "/etc/homelab-irmc.env"}, 503)

        if path == "/status":
            return self._json(status())
        if path == "/on":
            fire(["chassis", "power", "on"], "on")
            return self._json({"fired": "power on", "at": int(time.time())})
        if path == "/off":
            hard = query.get("hard", ["0"])[0] in ("1", "true", "yes")
            verb = "off" if hard else "soft"
            fire(["chassis", "power", verb], "off-hard" if hard else "off")
            return self._json({"fired": "power off", "mode": "hard" if hard else "soft",
                               "at": int(time.time())})
        if path == "/cycle":
            fire(["chassis", "power", "cycle"], "cycle")
            return self._json({"fired": "power cycle", "at": int(time.time())})
        return self._json({"error": "unknown endpoint", "path": path}, 404)

    def log_message(self, fmt, *args):
        print("%s %s" % (self.address_string(), fmt % args))


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
