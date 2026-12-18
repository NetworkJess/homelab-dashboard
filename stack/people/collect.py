#!/usr/bin/env python3
"""people-collect — who can log into what, across the lab. Runs on the Pi as root.

Feeds remote_probe.py to every host over ssh (stdin, so nothing is installed
there), adds the tailnet's own view of devices/users, and writes one JSON file
that the dashboard reads. Read-only by design: this only ever *looks*.

Hosts it cannot reach are reported as such — never guessed at.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PURPOSES = os.path.join(HERE, "accounts.yml")
PROBE = os.path.join(HERE, "remote_probe.py")
OUT = os.environ.get("PEOPLE_OUT", "/var/lib/homelab-dashboard/people.json")
KEYS = ["/root/.ssh/id_ed25519", "/opt/homelab/backup/id_ed25519",
        "/opt/homelab/gamesbox-ctl/id_ed25519"]

# id, friendly name, ssh target ("local" = the machine running this)
HOSTS = [
    ("pi-monitor", "Pi monitor", "local"),
    ("dev-homelab", "dev-homelab", "root@192.168.1.120"),
    ("hermes-agent", "hermes-agent", "root@192.168.1.121"),
    ("media", "media CT", "root@192.168.1.122"),
    ("pve-main", "pve-main", "root@192.168.1.10"),
    ("gamesbox", "gamesbox", "admin@192.168.1.12"),
]


def load_purposes():
    """accounts.yml — plain "host:user: purpose" lines, parsed without PyYAML."""
    exact, defaults = {}, {}
    section = None
    try:
        with open(PURPOSES) as fh:
            lines = fh.readlines()
    except OSError:
        return exact, defaults
    for raw in lines:
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            section = line.split(":")[0].strip()
            continue
        body = line.strip()
        if ":" not in body:
            continue
        # split on the LAST colon: keys are "host:user", which contains one
        key, _, val = body.rpartition(":")
        val = val.strip().strip('"').strip("'")
        if section == "accounts":
            exact[key.strip()] = val
        elif section == "defaults":
            defaults[key.strip()] = val
    return exact, defaults


def probe_local():
    with open(PROBE) as fh:
        code = fh.read()
    r = subprocess.run([sys.executable, "-"], input=code, capture_output=True, text=True, timeout=60)
    return json.loads(r.stdout or "{}"), r.stderr.strip()


def probe_remote(target):
    with open(PROBE) as fh:
        code = fh.read()
    last = ""
    for key in KEYS:
        if not os.path.exists(key):
            continue
        cmd = ["ssh", "-i", key, "-o", "BatchMode=yes", "-o", "ConnectTimeout=6",
               "-o", "StrictHostKeyChecking=accept-new", target, "python3 -"]
        try:
            r = subprocess.run(cmd, input=code, capture_output=True, text=True, timeout=45)
        except subprocess.TimeoutExpired:
            return None, "ssh timeout"
        if r.returncode == 0 and r.stdout.strip().startswith("{"):
            return json.loads(r.stdout), ""
        last = (r.stderr or "").strip().splitlines()[-1] if r.stderr.strip() else "no response"
        if "Permission denied" in last or "No such file" in last:
            continue          # try the next key
        return None, last
    return None, last or "no usable key"


def tailnet():
    """Devices and their owning users, straight from the tailnet's own view."""
    try:
        out = subprocess.run(["tailscale", "status", "--json"], capture_output=True,
                             text=True, timeout=15).stdout
        d = json.loads(out or "{}")
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)[:120]}

    owners = {}
    for uid, u in (d.get("User") or {}).items():
        owners[str(uid)] = (u.get("LoginName") or "").split("@")[0]

    nodes = []
    for n in (d.get("Peer") or {}).values():
        nodes.append({
            "name": n.get("HostName") or "",
            "os": n.get("OS"),
            "online": bool(n.get("Online")),
            "ip": (n.get("TailscaleIPs") or [""])[0],
            "user": owners.get(str(n.get("UserID")), ""),
            "tags": n.get("Tags") or [],
        })
    me = d.get("Self") or {}
    nodes.insert(0, {
        "name": me.get("HostName") or "self", "os": me.get("OS"), "online": True,
        "ip": (me.get("TailscaleIPs") or [""])[0],
        "user": owners.get(str(me.get("UserID")), ""), "tags": me.get("Tags") or [],
    })
    return {"devices": nodes}


def main():
    hosts = []
    for hid, name, target in HOSTS:
        started = time.time()
        data, err = probe_local() if target == "local" else probe_remote(target)
        entry = {"id": hid, "name": name, "target": target if target != "local" else "this host",
                 "reachable": data is not None, "took_ms": int((time.time() - started) * 1000)}
        if data is None:
            entry["error"] = err[:160]
        else:
            exact, defaults = load_purposes()
            for u in data.get("users", []):
                u["purpose"] = exact.get(f"{hid}:{u['name']}") or defaults.get(u["name"]) or ""
            entry["users"] = data.get("users", [])
            entry["extra"] = data.get("extra", {})
        hosts.append(entry)

    payload = {"generated": time.time(), "hosts": hosts, "tailnet": tailnet()}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(payload, fh, indent=1)
    os.replace(tmp, OUT)
    os.chmod(OUT, 0o644)

    reach = sum(1 for h in hosts if h["reachable"])
    users = sum(len(h.get("users", [])) for h in hosts)
    print(f"people: {reach}/{len(hosts)} hosts reachable, {users} accounts, wrote {OUT}")


if __name__ == "__main__":
    main()