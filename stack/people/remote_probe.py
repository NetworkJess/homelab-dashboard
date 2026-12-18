#!/usr/bin/env python3
"""Runs ON a host (fed over stdin by collect.py) and prints one JSON blob
describing its login accounts. Read-only: getent, id, sudo -l, lastlog, key counts.

Deliberately no writes, no sudo escalation beyond `sudo -l -U` (a listing), so it
is safe to run on any box in the lab, including ones you don't fully trust.
"""
import json
import os
import subprocess

SKIP = {"nobody", "systemd-network", "systemd-timesync", "systemd-resolve",
        "messagebus", "syslog", "uuidd", "tss", "sshd", "dnsmasq", "ntp",
        "netdata", "landscape", "_apt", "colord", "rtkit", "pulse", "avahi",
        "speech-dispatcher", "saned", "usbmux", "whoopsie", "polkitd",
        "geoclue", "gnome-remote-desktop", "cups-pk-helper", "fwupd-refresh"}
ADMIN_GROUPS = {"sudo", "wheel", "adm", "root"}


def run(cmd, **kw):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=15, **kw).stdout
    except subprocess.TimeoutExpired:
        return ""


def passwd_entries():
    out = run("getent passwd")
    users = []
    for line in out.splitlines():
        parts = line.split(":")
        if len(parts) < 7:
            continue
        name, _, uid, gid, gecos, home, shell = parts[:7]
        if name in SKIP or name.startswith("systemd-"):
            continue
        try:
            if int(uid) < 1000 and name != "root":
                continue
        except ValueError:
            continue
        users.append({"name": name, "uid": int(uid), "gid": int(gid), "gecos": gecos,
                      "home": home, "shell": shell})
    return users


def groups_of(name):
    out = run("id -nG %s" % name)
    return sorted(out.split())


def sudo_rights(name):
    """What sudo says this user may run. 'all' = unrestricted."""
    out = run("sudo -n -l -U %s 2>/dev/null" % name)
    if not out.strip():
        return "none"
    for line in out.splitlines():
        if "may run the following" in line:
            continue
        if "(ALL" in line or "ALL : ALL" in line:
            return "all"
    return "some"


def key_count(home):
    p = os.path.join(home, ".ssh", "authorized_keys")
    try:
        with open(p, "r", errors="replace") as fh:
            lines = [l for l in fh if l.strip() and not l.strip().startswith("#")]
        return len(lines)
    except OSError:
        return None


def last_login(name):
    out = run("lastlog -u %s 2>/dev/null" % name)
    if not out.strip():
        out = run("last -n 1 %s 2>/dev/null" % name) or ""
        line = out.strip().splitlines()[0] if out.strip().splitlines() else ""
        if not line or line.startswith("wtmp"):
            return "unknown"
        bits = line.split()
        return " ".join(bits[2:]) if len(bits) > 4 else bits[0]
    lines = out.strip().splitlines()
    if len(lines) < 2:
        return "unknown"
    tail = lines[-1].strip()
    if "Never logged in" in tail:
        return "never"
    # "root   pts/0  192.168.1.5  Fri Dec 18 09:12:44 +0000 2026"
    bits = tail.split()
    if len(bits) >= 5:
        return " ".join(bits[2:])
    return tail


def main():
    users = []
    for u in passwd_entries():
        groups = groups_of(u["name"])
        admin = bool(ADMIN_GROUPS & set(groups))
        rights = sudo_rights(u["name"]) if u["uid"] >= 1000 or u["name"] == "root" else "none"
        users.append(dict(u, groups=groups, admin=admin or rights == "all",
                          sudo=rights, keys=key_count(u["home"]),
                          last_login=last_login(u["name"])))
    extra = {}
    # Samba's own password database, when this host runs it
    pdb = run("pdbedit -L 2>/dev/null")
    if pdb.strip():
        extra["samba"] = [l.split(":")[0] for l in pdb.strip().splitlines() if ":" in l]
    print(json.dumps({"users": users, "extra": extra}))


if __name__ == "__main__":
    main()