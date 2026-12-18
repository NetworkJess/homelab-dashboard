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
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import threading
import time
import urllib.request
from urllib.parse import quote, unquote, urlparse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
SERVICES = ROOT / "services.json"
DATA_DIR = ROOT / "data"
METRICS = DATA_DIR / "metrics.json"
PORT = int(os.environ.get("PORT", "8090"))
# Optional same-origin proxy for the private spend service (see _proxy_openrouter).
OPENROUTER_PROXY_URL = os.environ.get("OPENROUTER_PROXY_URL", "")
SAMPLE_INTERVAL = int(os.environ.get("SAMPLE_INTERVAL", "20"))  # seconds
KEEP_SAMPLES = 30       # latency samples per service (~10 min at 20s)
EVENT_KEEP = 60
BUCKET_TTL_H = 26       # hourly uptime buckets kept for 26h

# --- roles -------------------------------------------------------------------
# Two separate identities, deliberately unequal:
#   admin  → the whole dashboard (LAN + tailnet), incl. power buttons and disks
#   mobile → the trimmed /m API only: counts, down list, host power, alerts
# Tokens are stored as sha256 hashes; the plaintext is shown once at creation.
# Tokens must survive reboots, so they live beside the flushed metrics, not on
# the tmpfs data dir (which is rebuilt empty on boot).
TOKENS = Path(os.environ.get("DASHBOARD_TOKENS", "/var/lib/homelab-dashboard/tokens.json"))
MOBILE_SCOPE = "mobile"
# server-side action proxies: the token holder can only reach these fixed verbs
ACTIONS = {
    "wake-gamesbox": ("http://127.0.0.1:8794/wake", "gamesbox waking"),
    "gamesbox-sleep": ("http://127.0.0.1:8794/sleep", "gamesbox suspending"),
    "gamesbox-reboot": ("http://127.0.0.1:8794/reboot", "gamesbox rebooting"),
    "gamesbox-off": ("http://127.0.0.1:8794/poweroff", "gamesbox shutting down"),
    "pve-on": ("http://127.0.0.1:8795/on", "pve-main powering on"),
    "pve-off": ("http://127.0.0.1:8795/off", "pve-main graceful shutdown"),
    "pve-cycle": ("http://127.0.0.1:8795/cycle", "pve-main cycling"),
}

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


# ---------- roles: mobile tokens -------------------------------------------
# Two deliberately unequal identities: admin = the whole dashboard (LAN +
# tailnet, power buttons, disks); mobile = the trimmed /m API only. Tokens are
# stored as sha256 hashes — the plaintext is printed once, at creation.
def _load_tokens():
    try:
        data = json.loads(TOKENS.read_text())
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_tokens(tokens):
    TOKENS.parent.mkdir(parents=True, exist_ok=True)
    tmp = TOKENS.with_suffix(".tmp")
    tmp.write_text(json.dumps(tokens, indent=2))
    os.replace(tmp, TOKENS)
    try:
        os.chmod(TOKENS, 0o600)
    except OSError:
        pass


def _hash(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def new_token(label, scope=MOBILE_SCOPE):
    raw = secrets.token_urlsafe(32)
    tokens = _load_tokens()
    tokens.append({"label": label, "scope": scope, "hash": _hash(raw),
                   "created": int(time.time()), "last_used": None, "uses": 0})
    _save_tokens(tokens)
    return raw


def token_ok(raw):
    if not raw:
        return None
    h = _hash(raw)
    tokens = _load_tokens()
    hit = next((t for t in tokens if t.get("hash") == h), None)
    if not hit:
        return None
    hit["last_used"] = int(time.time())
    hit["uses"] = int(hit.get("uses") or 0) + 1
    try:
        _save_tokens(tokens)
    except OSError:
        pass
    return hit


# ---------- admin login ------------------------------------------------------
# LAN/tailnet door for the full dashboard. Password is stored as a scrypt hash in
# the env file; sessions are in-memory (a restart logs everyone out) and carried
# in an HttpOnly cookie. Requests arriving from 127.0.0.1 that carry Tailscale's
# identity header are already authenticated by the tailnet — that is how the
# laptop gets in without a VPN prompt.
SESSIONS = {}          # sha256(token) -> expiry epoch
SESSIONS_FILE = Path(os.environ.get("DASHBOARD_SESSIONS", "/var/lib/homelab-dashboard/sessions.json"))
SESSION_TTL = 12 * 3600
COOKIE = "hl_session"
PASSWORD_HASH = os.environ.get("DASHBOARD_PASSWORD_HASH", "")


def hash_password(pw, salt=None, n=2 ** 14, r=8, p=1):
    salt = salt or secrets.token_hex(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt.encode(), n=n, r=r, p=p, dklen=32)
    return f"$scrypt${n}${r}${p}${salt}${dk.hex()}"


def verify_password(pw):
    if not PASSWORD_HASH.startswith("$scrypt$"):
        return False
    _, _, n, r, p, salt, hexed = PASSWORD_HASH.split("$")
    try:
        dk = hashlib.scrypt(pw.encode(), salt=salt.encode(), n=int(n), r=int(r), p=int(p), dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk.hex(), hexed)


def _load_sessions():
    """Sessions live on disk so a deploy/restart doesn't log you out.

    Stored as sha256(token) -> expiry: the cookie secret never sits in the file.
    """
    try:
        data = json.loads(SESSIONS_FILE.read_text())
        now = time.time()
        return {k: float(v) for k, v in data.items() if float(v) > now}
    except (OSError, ValueError):
        return {}


def _save_sessions():
    try:
        SESSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = SESSIONS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(SESSIONS))
        os.replace(tmp, SESSIONS_FILE)
        os.chmod(SESSIONS_FILE, 0o600)
    except OSError:
        pass


def issue_session():
    tok = secrets.token_urlsafe(32)
    SESSIONS[hashlib.sha256(tok.encode()).hexdigest()] = time.time() + SESSION_TTL
    _save_sessions()
    return tok


def session_ok(tok):
    if not tok:
        return False
    key = hashlib.sha256(tok.encode()).hexdigest()
    exp = SESSIONS.get(key)
    if not exp:
        return False
    if exp < time.time():
        SESSIONS.pop(key, None)
        _save_sessions()
        return False
    return True


SESSIONS = _load_sessions()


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


_pve_disks: dict = {"ts": 0.0, "data": []}


PEOPLE_FILE = Path(os.environ.get("PEOPLE_FILE", "/var/lib/homelab-dashboard/people.json"))


def people():
    """Account inventory, collected by the people-collect timer on this host."""
    try:
        data = json.loads(PEOPLE_FILE.read_text())
        data["age"] = round(time.time() - data.get("generated", 0), 0)
        return data
    except (OSError, ValueError):
        return {"error": "no inventory yet — people-collect has not run", "hosts": [], "tailnet": {}}


ANSIBLE_FILE = Path(os.environ.get("ANSIBLE_FILE", "/var/lib/homelab-dashboard/ansible.json"))


IMAGE_DIR = Path(os.environ.get("IMAGE_DIR", "/mnt/homelab/backups/pi-monitor/images"))
IMAGE_RE = re.compile(r"^pi-monitor-[0-9]{8}(-[0-9]{4})?(-shrunk2)?\.img\.zst$")
# no address baked in: the lab sets METRICS_URL in the unit's EnvironmentFile
METRICS_URL = os.environ.get("METRICS_URL", "http://127.0.0.1:8097/metrics")
_metrics: dict = {"ts": 0.0, "data": None, "error": None}


def image_info():
    """Newest SD-card image on the share, for the rail's download link."""
    try:
        files = [p for p in IMAGE_DIR.iterdir() if IMAGE_RE.match(p.name)]
    except OSError as exc:
        return {"error": str(exc)[:120]}
    if not files:
        return {"error": "no images yet"}
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    newest = files[0]
    st = newest.stat()
    sha = ""
    side = newest.with_name(newest.name + ".sha256")
    try:
        sha = side.read_text().split()[0][:12]
    except OSError:
        pass
    others = []
    for p in files[1:3]:
        others.append({"name": p.name, "size": p.stat().st_size,
                       "url": "/api/image/" + quote(p.name)})
    return {"name": newest.name, "size": st.st_size,
            "mtime": st.st_mtime, "age": round(time.time() - st.st_mtime),
            "sha": sha, "older": max(0, len(files) - 1), "others": others,
            "url": "/api/image/" + quote(newest.name)}


def host_metrics():
    """Live per-host metrics from the beszel-metrics bridge on the media CT.

    Failure is never fatal: the last good payload is served with its age, so the
    panel degrades to 'stale' instead of blanking when Beszel is down.
    """
    if _metrics["data"] is not None and time.time() - _metrics["ts"] < 20:
        d = dict(_metrics["data"])
        d["age"] = round(time.time() - _metrics["ts"])
        return d
    try:
        with urllib.request.urlopen(METRICS_URL, timeout=4) as r:
            _metrics["data"] = json.loads(r.read())
            _metrics["ts"] = time.time()
            _metrics["error"] = None
    except Exception as exc:  # noqa: BLE001
        _metrics["error"] = str(exc)[:120]
    if _metrics["data"] is None:
        return {"error": _metrics["error"] or "no metrics yet", "hosts": []}
    d = dict(_metrics["data"])
    d["age"] = round(time.time() - _metrics["ts"])
    if _metrics["error"]:
        d["stale"] = True
    return d


_samba: dict = {"ts": 0.0, "data": None}


def samba_state(force=False):
    """Panel-managed SMB accounts + shares (cached: it ssh's to dev-homelab)."""
    if not force and _samba["data"] is not None and time.time() - _samba["ts"] < 60:
        return _samba["data"]
    code, out = _run(["sudo", "-n", "/usr/local/bin/lab-samba", "list"], 30)
    try:
        data = json.loads(out[out.index("{"):]) if "{" in out else {}
    except ValueError:
        data = {}
    if code != 0 or not data:
        data = {"error": out.strip()[:200]}
    _samba["data"] = data
    _samba["ts"] = time.time()
    return data


def ansible_drift():
    """What `users.yml --check` last said. Written by the ansible-drift timer."""
    try:
        d = json.loads(ANSIBLE_FILE.read_text())
        d["age"] = round(time.time() - d.get("generated", 0))
        return d
    except (OSError, ValueError):
        return {"error": "no drift data yet", "hosts": [], "total_changes": 0}


AUDIT_FILE = Path(os.environ.get("AUDIT_FILE", "/var/lib/homelab-dashboard/actions.log"))


def audit(action, detail, ok, **extra):
    """One JSON line per dashboard-initiated action. Append-only, world-readable
    so the panel can show it without a second service."""
    rec = {"ts": time.time(), "action": action, "detail": detail, "ok": bool(ok)}
    rec.update(extra)
    try:
        with AUDIT_FILE.open("a") as fh:
            fh.write(json.dumps(rec) + "\n")
        os.chmod(AUDIT_FILE, 0o644)
    except OSError:
        pass


def audit_tail(n=40):
    try:
        lines = AUDIT_FILE.read_text().splitlines()[-n:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            d = json.loads(line)
            d["ago"] = round(time.time() - d.get("ts", 0))
            out.append(d)
        except ValueError:
            continue
    return list(reversed(out))


def _run(cmd, timeout):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s"


def pve_physical_disks(fetch=True):
    """Physical drives as Proxmox reports them (model, health, wear).

    `fetch=False` returns only what the background thread has already collected —
    the request path must never wait on this: disks/list runs smartctl per drive
    and takes seconds (or 25 s if the host is hung), which would stall the page.
    """
    if not PVE_TOKEN:
        return []
    if not fetch:
        return _pve_disks["data"]
    if time.time() - _pve_disks["ts"] < 120:
        return _pve_disks["data"]
    try:
        # this endpoint runs smartctl per device and answers slowly — give it room
        rows = pve_get("/nodes/%s/disks/list" % PVE_NODE, timeout=25.0) or []
        out = []
        for d in rows:
            out.append({
                "dev": d.get("devpath"), "model": (d.get("model") or "").strip(),
                "vendor": (d.get("vendor") or "").strip(), "type": d.get("type"),
                "size": d.get("size") or 0, "health": d.get("health") or "?",
                "wear": d.get("wearout"), "used": d.get("used") or "",
                "serial": d.get("serial") or "", "rpm": d.get("rpm"),
            })
        _pve_disks["data"] = out
        _pve_disks["ts"] = time.time()
        return out
    except Exception:
        return _pve_disks["data"]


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
        storages = []
        try:
            for st in pve_get(f"/nodes/{node['node']}/storage"):
                total = st.get("total") or 0
                if not total:
                    continue
                storages.append({
                    "name": st.get("storage"), "type": st.get("type"),
                    "used": st.get("used") or 0, "total": total,
                    "avail": st.get("avail") or 0,
                    "content": (st.get("content") or "").split(",")[0],
                    "active": bool(st.get("active", 1)),
                })
        except Exception:
            storages = []
        return {
            "node": {
                "name": node.get("node"), "status": node.get("status", "unknown"),
                "cpu": round((node.get("cpu") or 0) * 100, 1), "cpus": node.get("maxcpu") or 0,
                "mem": node.get("mem") or 0, "maxmem": node.get("maxmem") or 0,
                "disk": node.get("disk") or 0, "maxdisk": node.get("maxdisk") or 0,
                "uptime": node.get("uptime") or 0,
            },
            "guests": guests,
            "storages": storages,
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
        r.update({k: s.get(k) for k in ("name", "desc", "group", "host", "url", "kind")})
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
    # Proxmox is a network call against a machine that can hang: it runs in its
    # own thread (pve_loop) and this only ever reads the cache. When pve-main is
    # frozen, /api/status must keep answering — that is exactly when it matters.
    px = dict(_pve.get("data") or {}) if _pve.get("data") else None
    px_age = round(time.time() - _pve["ts"], 1) if _pve.get("ts") else None
    if px is not None:
        px["age"] = px_age
        with _lock:
            px["history"] = [h["cpu"] for h in _history.get("pve", [])]
        if px_age is not None and px_age > 90:
            px = {"error": f"pve-main not answering ({int(px_age)}s stale)", "age": px_age}
    up = sum(1 for r in out if r["state"] == "up")
    return {
        "ts": ts,
        "site": cfg.get("site", {}),
        "groups": cfg.get("groups", []),
        "services": out,
        "summary": {"up": up, "total": len(out)},
        "events": events,
        "proxmox": px,
        "proxmox_configured": bool(PVE_TOKEN),
        "sampler": {"interval": SAMPLE_INTERVAL, "samples_per_service": KEEP_SAMPLES},
    }


_pve: dict = {"ts": 0.0, "data": None}


def pve_loop():
    """Poll Proxmox on its own thread, with a short leash.

    A hung host used to stall the sampler (three 4 s calls) and freeze the whole
    dashboard — the page kept showing old numbers exactly when the lab was down.
    """
    failures = 0
    while True:
        started = time.time()
        try:
            pve_physical_disks()          # slow (smartctl per disk) — own 2-min cache
            data = read_proxmox()
            if data and "error" not in data:
                failures = 0
                _pve["ts"] = time.time()
                _pve["data"] = data
                with _lock:
                    hist = _history.setdefault("pve", [])
                    node = data["node"]
                    hist.append({"ts": _pve["ts"], "cpu": node["cpu"],
                                 "mem": round(100.0 * node["mem"] / node["maxmem"], 1) if node["maxmem"] else 0})
                    del hist[:-60]
            else:
                failures += 1
                if failures >= 2:
                    _pve["ts"] = 0.0           # mark stale after two misses
        except Exception:
            failures += 1
            if failures >= 2:
                _pve["ts"] = 0.0
        spent = time.time() - started
        time.sleep(max(5.0, min(20.0, 15.0 - spent + failures * 5)))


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

    def disks():
        """Real mounted filesystems, biggest first. Skips tmpfs/overlay/pseudo."""
        keep = {"ext4", "ext3", "xfs", "btrfs", "vfat", "f2fs", "cifs", "nfs", "nfs4", "zfs"}
        seen, out = set(), []
        for line in one("/proc/mounts").splitlines():
            parts = line.split()
            if len(parts) < 3 or parts[2] not in keep:
                continue
            mp = parts[1].replace("\\040", " ")
            if mp in seen or mp.startswith(("/proc", "/sys", "/dev", "/run", "/boot")):
                continue
            try:
                st = os.statvfs(mp)
            except OSError:
                continue
            total = st.f_blocks * st.f_frsize
            if total < 64 * 1024 * 1024:      # ignore tiny pseudo mounts
                continue
            seen.add(mp)
            # one row per device: /var/tmp is the same ext4 as /, so only the
            # first (shortest) mount path represents that device
            device = parts[0]
            if any(d["device"] == device for d in out):
                continue
            out.append({
                "mount": mp, "fs": parts[2], "device": device,
                "used": total - st.f_bfree * st.f_frsize, "total": total,
                "avail": st.f_bavail * st.f_frsize,
            })
        out.sort(key=lambda d: d["total"], reverse=True)
        return out
    try:
        up = float(one("/proc/uptime").split()[0])
    except (ValueError, IndexError):
        up = 0
    def access():
        """Hosts the dashboard can offer an SSH jump to (registry devices only)."""
        out = []
        try:
            raw = json.loads(SERVICES.read_text())
            rows = raw.get("services") if isinstance(raw, dict) else raw
            for s in rows:
                if s.get("kind") != "device":
                    continue
                host = (s.get("host") or "").split(":")[0]
                if not host or ("ssh" in s and not s.get("ssh")):
                    continue      # no sshd on this device (TV box, iRMC web, AP)
                out.append({"id": s["id"], "name": s.get("name", s["id"]),
                            "user": s.get("ssh") or "root", "host": host})
        except Exception:
            pass
        return out

    return {
        "host": socket.gethostname(),
        "access": access(),
        # the UI builds the terminal URL from the page's own origin: plain HTTP on
        # the LAN (8800), HTTPS on the tailnet (8443, a second tailscale serve port)
        "sshterm": {
            "http_port": int(os.environ.get("SSHTERM_PORT_HTTP", "8800")),
            "https_port": int(os.environ.get("SSHTERM_PORT_HTTPS", "8443")),
        },
        "uptime_s": up,
        "load": [round(x, 2) for x in os.getloadavg()],
        "mem": mem(),
        "disk": disk,
        "disks": disks(),
        "physical": pve_physical_disks(fetch=False),
        "people": people(),
        "ansible": ansible_drift(),
        "samba": samba_state(),
        "metrics": host_metrics(),
        "image": image_info(),
        "actions": audit_tail(12),
        "cpu_count": os.cpu_count(),
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(STATIC), **kw)

    def log_message(self, fmt, *args):
        # args[0] can be an HTTPStatus (send_error -> log_error), not a str
        if "/api/" not in str(args[0] if args else ""):
            super().log_message(fmt, *args)

    def _session_ok(self):
        return session_ok(self._cookie_token())

    def _samba_op(self, body):
        """Create/modify SMB accounts and share membership. Audited, argv-only."""
        op = str(body.get("op", ""))
        user = str(body.get("user", ""))
        share = str(body.get("share", ""))
        allowed = {"create", "passwd", "disable", "enable", "delete", "grant", "revoke",
                   "share-add", "share-del"}
        if op not in allowed:
            return {"error": "operation not allowed"}
        cmd = ["sudo", "-n", "/usr/local/bin/lab-samba", op]
        if user:
            cmd.append(user)
        if share:
            cmd.append(share)
        if op == "share-add":
            subdir = str(body.get("subdir", "")).strip()
            if subdir:
                cmd.append(subdir)
            if body.get("ro"):
                cmd.append("ro")
        code, out = _run(cmd, 60)
        try:
            res = json.loads(out[out.index("{"):]) if "{" in out else {"raw": out.strip()}
        except ValueError:
            res = {"raw": out.strip()[:300]}
        ok = code == 0 and not res.get("error")
        detail = f"{op} {user}".strip() + (f" on {share}" if share else "")
        audit("samba." + op, detail, ok, exit=code,
              error=res.get("error", ""), password_issued=bool(res.get("password")))
        samba_state(force=True)
        res["ok"] = ok
        res["samba"] = _samba["data"]
        return res

    def _apply_drift(self):
        """Run the allowlisted wrapper, then refresh the report. Audited."""
        started = time.time()
        code, out = _run(["sudo", "-n", "/usr/local/bin/lab-apply"], 300)
        recap = [l for l in out.splitlines() if "changed=" in l and ":" in l]
        ok = code == 0
        audit("apply-drift", "users.yml applied" if ok else f"failed (exit {code})", ok,
              seconds=round(time.time() - started, 1),
              recap=recap[-6:], tail=out.splitlines()[-8:] if not ok else [])
        _run(["sudo", "-n", "/usr/local/bin/lab-drift"], 300)   # refresh the panel
        drift = ansible_drift()
        return {"ok": ok, "exit": code, "recap": recap, "drift": drift,
                "actions": audit_tail(20), "seconds": round(time.time() - started, 1)}

    def _json(self, payload, code=200):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ---------- auth helpers ----------
    PUBLIC = ("/login", "/health", "/manifest.json", "/favicon.ico",
              "/icon-192.svg", "/icon-512.svg", "/icon-192.png", "/icon-512.png", "/icon-180.png")

    def _cookie_token(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return v
        return ""

    def _tailnet_identity(self):
        # tailscale serve proxies from 127.0.0.1 and adds this header; trusting it
        # only on loopback keeps it unspoofable from the LAN.
        if self.client_address[0] not in ("127.0.0.1", "::1"):
            return ""
        return self.headers.get("Tailscale-User-Login") or ""

    def _authed(self):
        return bool(session_ok(self._cookie_token()) or self._tailnet_identity())

    def _public(self, path):
        return path in self.PUBLIC or path.startswith("/m/") or path.startswith("/m")

    # ---------- mobile (token-scoped) ----------
    def _caller(self, allow_cookie=False):
        auth = self.headers.get("Authorization", "")
        raw = auth[7:].strip() if auth.startswith("Bearer ") else self.headers.get("X-Dashboard-Token", "").strip()
        if not raw and allow_cookie:
            # A cookie is shared between the browser tab and the installed PWA (they
            # have separate localStorage), which is why the app kept asking again.
            # Cookies are only accepted for the read endpoint — actions need the
            # header, so a cross-site form post can't fire anything.
            for part in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "hl_device":
                    raw = v
                    break
        return token_ok(raw)

    def _mobile_status(self):
        st = current_status()
        px = st.get("proxmox") or {}
        hosts = {}
        for key, url in (("pve", "http://127.0.0.1:8795/status"), ("gamesbox", "http://127.0.0.1:8794/status")):
            try:
                with urllib.request.urlopen(url, timeout=3) as r:
                    hosts[key] = json.load(r)
            except Exception:
                hosts[key] = None
        # host detail for the mobile view: enough to be useful, nothing that needs
        # scrolling or a chart. pve figures come from the proxmox payload, gamesbox
        # from its own stats API.
        node = (px.get("node") or {})
        guests = px.get("guests") or []
        gb = hosts.get("gamesbox") or {}
        return {
            "ts": st.get("ts"),
            "summary": st.get("summary"),
            "down": [{"name": s["name"], "state": s["state"]} for s in st.get("services", []) if s.get("state") != "up"],
            "events": [{"ts": e.get("ts"), "name": e.get("name"), "type": e.get("type"), "after": e.get("after")}
                       for e in (st.get("events") or [])[-8:]],
            "hosts": {
                "pve": {
                    "power": (hosts.get("pve") or {}).get("power") or "unknown",
                    "cpu": node.get("cpu"),
                    "mem_pct": (round(100 * node.get("mem", 0) / node["maxmem"]) if node.get("maxmem") else None),
                    "guests_running": sum(1 for g in guests if g.get("status") == "running"),
                    "guests_total": len(guests),
                    "uptime": node.get("uptime"),
                },
                "gamesbox": {
                    "state": "awake" if hosts.get("gamesbox") else "asleep",
                    "gpu": (gb.get("gpu") or {}).get("util"),
                    "temp": (gb.get("gpu") or {}).get("temp"),
                    "streaming": bool(gb.get("streaming")),
                },
            },
            "sample_interval": (st.get("sampler") or {}).get("interval"),
        }

    def _action(self, name):
        if name not in ACTIONS:
            return self._json({"error": "unknown action", "actions": sorted(ACTIONS)}, 404)
        url, label = ACTIONS[name]
        try:
            with urllib.request.urlopen(url, timeout=8) as r:
                body = r.read().decode()
            return self._json({"ok": True, "action": name, "say": label, "upstream": body[:200]})
        except Exception as exc:  # noqa: BLE001
            return self._json({"ok": False, "action": name, "error": str(exc)}, 502)

    def _read_body(self):
        """Form body, chunked or not. Cloudflare forwards POSTs chunked (no
        Content-Length), so reading only Content-Length silently saw an empty
        password and rejected every login through the tunnel."""
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            data = b""
            while True:
                line = self.rfile.readline().strip()
                if not line:
                    continue
                try:
                    size = int(line.split(b";")[0], 16)
                except ValueError:
                    break
                if size == 0:
                    self.rfile.readline()
                    break
                data += self.rfile.read(size)
                self.rfile.readline()
            return data.decode(errors="replace")
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length).decode(errors="replace") if length else ""

    def do_POST(self):
        path = self.path.split("?")[0]
        if path in ("/login", "/logout"):
            body = self._read_body()
            fields = dict(p.split("=", 1) for p in body.split("&") if "=" in p)
            from urllib.parse import unquote_plus
            if path == "/logout":
                SESSIONS.pop(hashlib.sha256(self._cookie_token().encode()).hexdigest(), None)
                _save_sessions()
                self.send_response(302)
                self.send_header("Location", "/login")
                self.send_header("Set-Cookie", f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")
                self.end_headers()
                return
            pw = unquote_plus(fields.get("password", "").replace("+", " "))
            if verify_password(pw):
                tok = issue_session()
                secure = "; Secure" if (self.headers.get("X-Forwarded-Proto") == "https" or self.headers.get("Origin", "").startswith("https")) else ""
                self.send_response(302)
                self.send_header("Location", "/")
                self.send_header("Set-Cookie", f"{COOKIE}={tok}; Path=/; Max-Age={SESSION_TTL}; HttpOnly; SameSite=Strict{secure}")
                self.end_headers()
                return
            self.send_response(302)
            self.send_header("Location", "/login?bad=1")
            self.end_headers()
            return
        if path == "/api/samba":
            if not self._session_ok() or self.headers.get("X-Requested-With") != "dashboard":
                return self._json({"error": "session required"}, 401)
            try:
                body = json.loads(self._read_body() or "{}")
            except ValueError:
                return self._json({"error": "bad json"}, 400)
            return self._json(self._samba_op(body), 200)

        if path == "/api/drift-check":
            if not self._session_ok() or self.headers.get("X-Requested-With") != "dashboard":
                return self._json({"error": "session required"}, 401)
            _run(["sudo", "-n", "/usr/local/bin/lab-drift"], 300)
            drift = ansible_drift()
            audit("drift-check", "users.yml --check", True,
                  pending=drift.get("total_changes", 0))
            return self._json({"ok": True, "drift": drift, "actions": audit_tail(20)}, 200)

        if path == "/api/apply-drift":
            # Admin-only, and only from the dashboard's own JS: the cookie alone
            # would be forgeable cross-site, so we require a header no form can set.
            if not self._session_ok() or self.headers.get("X-Requested-With") != "dashboard":
                return self._json({"error": "session required"}, 401)
            return self._json(self._apply_drift(), 200)

        # no CSRF token needed for /m: the credential is a bearer token, not a cookie
        if path.startswith("/m/"):
            rec = self._caller()
            if not rec:
                return self._json({"error": "token required"}, 401)
            name = path[len("/m/"):]
            if name == "status":
                return self._json(self._mobile_status())
            return self._action(name)
        return self._json({"error": "not found"}, 404)

    @staticmethod
    def _wants_mobile(ua):
        ua = (ua or "").lower()
        return any(t in ua for t in ("android", "iphone", "ipod", "ipad", "mobile safari", "mobi"))

    def do_GET(self):
        path = self.path.split("?")[0]
        # one hostname, two doors: a phone hitting the root goes to the trimmed
        # view, a desktop goes to the dashboard login. /m stays reachable directly.
        if path == "/" and self._wants_mobile(self.headers.get("User-Agent", "")):
            self.send_response(302)
            self.send_header("Location", "/m/")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        if path == "/login":
            return self._serve_login()
        if not self._authed() and not self._public(path):
            if path.startswith("/api/") or path.startswith("/m/"):
                return self._json({"error": "login required"}, 401)
            self.send_response(302)
            self.send_header("Location", "/login")
            self.end_headers()
            return
        if path.startswith("/api/image/"):
            if not self._session_ok():
                self.send_response(302)
                self.send_header("Location", "/login")
                self.end_headers()
                return
            name = unquote(path[len("/api/image/"):])
            if not IMAGE_RE.match(name):
                return self._json({"error": "not an image I serve"}, 404)
            target = IMAGE_DIR / name
            try:
                size = target.stat().st_size
                fh = open(target, "rb")
            except OSError:
                return self._json({"error": "image not found"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", "application/zstd")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % name)
            self.end_headers()
            try:
                while True:
                    chunk = fh.read(1 << 20)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                fh.close()
            return

        if path == "/m/status":
            if not self._caller(allow_cookie=True):
                return self._json({"error": "token required"}, 401)
            return self._json(self._mobile_status())
        if path == "/api/status":
            return self._json(current_status())
        if path == "/api/system":
            return self._json(read_system())
        if path == "/api/openrouter":
            return self._proxy_openrouter()
        if path == "/health":
            return self._json({"ok": True})
        return super().do_GET()

    def _serve_login(self):
        page = (STATIC / "login.html").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(page)

    def _proxy_openrouter(self):
        """Same-origin proxy for the private OpenRouter spend service.

        Off unless OPENROUTER_PROXY_URL is set (private env file), so the public
        repo carries no private endpoints. Why a proxy at all: when the dashboard
        is served over HTTPS (tailscale serve), a direct fetch to
        ``https://host:8787`` is blocked as mixed content and 8787 is not
        published across the tailnet — same-origin keeps one URL working
        everywhere.
        """
        if not OPENROUTER_PROXY_URL:
            return self._json({"error": "not configured"}, 404)
        try:
            with urllib.request.urlopen(OPENROUTER_PROXY_URL, timeout=8) as up:
                body = up.read()
        except Exception as exc:  # noqa: BLE001
            return self._json({"error": "upstream: %s" % exc}, 502)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        if self.path.startswith("/api/"):
            self.send_header("Access-Control-Allow-Origin", "*")
        else:
            # Static files must be revalidated every time. Without this, browsers
            # heuristically cache old app.js/styles.css and pair them with a new
            # index.html -> a broken page that looks like a site bug.
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def _cli():
    import sys
    if len(sys.argv) > 2 and sys.argv[1] == "--token-add":
        print(new_token(sys.argv[2]))
        raise SystemExit(0)
    if len(sys.argv) > 2 and sys.argv[1] == "--token-rm":
        tokens = _load_tokens()
        keep = [t for t in tokens if t.get("label") != sys.argv[2]]
        _save_tokens(keep)
        print(f"removed {len(tokens) - len(keep)} token(s) labelled {sys.argv[2]}")
        raise SystemExit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "--hash-password":
        import getpass
        pw = getpass.getpass("new admin password: ")
        if pw != getpass.getpass("repeat: "):
            print("passwords differ")
            raise SystemExit(1)
        print("DASHBOARD_PASSWORD_HASH=" + hash_password(pw))
        print("# put that line in /etc/homelab-dashboard.env, then: systemctl restart homelab-dashboard")
        raise SystemExit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "--token-list":
        for t in _load_tokens():
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(t.get("created") or 0))
            used = t.get("last_used")
            seen = time.strftime("%Y-%m-%d %H:%M", time.localtime(used)) if used else "never"
            print(f'{t.get("label"):20} {t.get("scope"):8} created {when}  last {seen}  uses {t.get("uses") or 0}')
        raise SystemExit(0)


if __name__ == "__main__":
    _cli()
    if not PASSWORD_HASH:
        # No hash in the env yet. Reuse the generated one if it exists — minting a
        # fresh password on every restart would silently invalidate it.
        _p = Path("/var/lib/homelab-dashboard/initial-password.txt")
        try:
            _pw = _p.read_text().strip()
        except OSError:
            _pw = ""
        if not _pw:
            _pw = secrets.token_urlsafe(12)
            try:
                _p.parent.mkdir(parents=True, exist_ok=True)
                _p.write_text(_pw + "\n")
                os.chmod(_p, 0o600)
                print(f"admin password generated -> {_p}", flush=True)
            except OSError:
                print(f"admin password (set DASHBOARD_PASSWORD_HASH to change): {_pw}", flush=True)
        PASSWORD_HASH = hash_password(_pw)
    load_history()
    threading.Thread(target=sampler_loop, daemon=True).start()
    threading.Thread(target=pve_loop, daemon=True).start()

    def _warm():
        pve_physical_disks()          # first fill, off the request path
    threading.Thread(target=_warm, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"homelab dashboard on http://0.0.0.0:{PORT} (sample every {SAMPLE_INTERVAL}s)", flush=True)
    srv.serve_forever()
