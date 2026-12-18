#!/usr/bin/env python3
"""samba-manage — accounts and shares for the SMB box (dev-homelab), driven from
the dashboard. Runs as root ON .120; never takes a shell string from the web.

  samba-manage.py list
  samba-manage.py create  <user>
  samba-manage.py passwd  <user>
  samba-manage.py disable <user>
  samba-manage.py enable  <user>
  samba-manage.py grant   <user> <share>
  samba-manage.py revoke  <user> <share>
  samba-manage.py share-add <share> <subdir> [ro]
  samba-manage.py share-del <share>

Design: one JSON registry (/etc/samba/shares.json) is the source of truth;
/etc/samba/shares.d/<share>.conf files are *rendered* from it, so a share is
never half-edited. Passwords are generated here and printed once as JSON — they
are never taken from the caller.
"""
import json
import os
import re
import secrets
import subprocess
import sys

REGISTRY = os.environ.get("SAMBA_REGISTRY", "/etc/samba/shares.json")
# One rendered file: this Samba build does NOT expand a wildcard in `include`,
# so smb.conf points at a single /etc/samba/shares.conf we rewrite whole.
SHARES_OUT = os.environ.get("SAMBA_SHARES", "/etc/samba/shares.conf")
BASE = "/workspace"
USER_RE = re.compile(r"^[a-z][a-z0-9_-]{2,31}$")
SHARE_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
RESERVED = {"root", "admin", "nobody"}


def run(cmd, check=False):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if check and p.returncode != 0:
        raise SystemExit(p.stderr.strip() or f"{cmd[0]} failed")
    return p


def load():
    try:
        with open(REGISTRY) as fh:
            return json.load(fh)
    except FileNotFoundError:
        return {"users": {}, "shares": {}}


def save(data):
    tmp = REGISTRY + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, REGISTRY)
    os.chmod(REGISTRY, 0o640)


def render(data):
    """Rewrite the rendered share file from the registry. Idempotent."""
    os.makedirs(os.path.dirname(SHARES_OUT), exist_ok=True)
    blocks = []
    for name, s in data["shares"].items():
        users = s.get("users") or []
        body = [
            f"[{name}]",
            f"   comment = {s.get('comment', name)}",
            f"   path = {s['path']}",
            f"   valid users = {' '.join(users) if users else 'nobody'}",
            f"   read only = {'No' if s.get('writable', True) else 'Yes'}",
            f"   create mask = 0664",
            f"   directory mask = 02775",
            f"   force user = {s.get('force_user', 'admin')}",
            f"   force group = {s.get('force_group', 'admin')}",
            f"   veto files = /lost+found/",
            "",
        ]
        blocks.append("\n".join(body))
    tmp = SHARES_OUT + ".tmp"
    with open(tmp, "w") as fh:
        fh.write("# rendered by DevEnv/samba/samba-manage.py — do not hand-edit\n")
        fh.write("\n".join(blocks) + "\n")
    os.replace(tmp, SHARES_OUT)
    os.chmod(SHARES_OUT, 0o644)
    run(["systemctl", "reload", "smbd"])


def main():
    if len(sys.argv) < 2:
        print(json.dumps({"error": "usage: samba-manage.py <op> ..."}))
        return 2
    op = sys.argv[1]
    args = sys.argv[2:]
    data = load()

    if op == "render":
        render(data)
        print(json.dumps({"ok": True, "shares": sorted(data["shares"])}))
        return 0

    if op == "list":
        print(json.dumps({"users": data["users"], "shares": data["shares"]}, indent=1))
        return 0

    if op in ("create", "passwd", "disable", "enable"):
        if not args or not USER_RE.match(args[0]):
            print(json.dumps({"error": "invalid username (a-z, 3-32 chars)"}))
            return 2
        user = args[0]
        if op == "create" and user in RESERVED:
            print(json.dumps({"error": "that name is managed outside the panel"}))
            return 2
        if op == "create":
            run(["groupadd", "-f", "smbusers"])
            run(["useradd", "-M", "-s", "/usr/sbin/nologin", "-g", "smbusers", user])
            data["users"][user] = {"enabled": True}
        if user not in data["users"] and op != "create":
            print(json.dumps({"error": f"no such panel-managed user: {user}"}))
            return 2
        if op in ("create", "passwd"):
            pw = secrets.token_urlsafe(12)
            p = subprocess.run(["smbpasswd", "-s", "-a", user], input=f"{pw}\n{pw}\n",
                               text=True, capture_output=True, timeout=30)
            if p.returncode != 0:
                print(json.dumps({"error": p.stdout.strip() or p.stderr.strip() or "smbpasswd failed"}))
                return 1
        if op == "disable":
            run(["smbpasswd", "-d", user]); data["users"][user]["enabled"] = False
        if op == "enable":
            run(["smbpasswd", "-e", user]); data["users"][user]["enabled"] = True
        save(data)
        out = {"ok": True, "user": user, "op": op}
        if op in ("create", "passwd"):
            out["password"] = pw          # shown once, never stored
        print(json.dumps(out))
        return 0

    if op == "delete":
        if not args or not USER_RE.match(args[0]) or args[0] not in data["users"]:
            print(json.dumps({"error": "not a panel-managed account"}))
            return 2
        if args[0] in RESERVED:
            print(json.dumps({"error": f"{args[0]} is your main account — delete it by hand if you really mean it"}))
            return 2
        user = args[0]
        run(["smbpasswd", "-x", user])
        run(["userdel", "-r", user])
        data["users"].pop(user, None)
        for s in data["shares"].values():
            if user in (s.get("users") or []):
                s["users"] = [u for u in s["users"] if u != user]
        save(data)
        render(data)
        print(json.dumps({"ok": True, "user": user, "deleted": True}))
        return 0

    if op in ("grant", "revoke"):
        if len(args) < 2 or not USER_RE.match(args[0]) or not SHARE_RE.match(args[1]):
            print(json.dumps({"error": "usage: grant|revoke <user> <share>"}))
            return 2
        user, share = args
        if share not in data["shares"]:
            print(json.dumps({"error": f"no such share: {share}"}))
            return 2
        users = set(data["shares"][share].get("users") or [])
        users.add(user) if op == "grant" else users.discard(user)
        data["shares"][share]["users"] = sorted(users)
        save(data)
        render(data)
        print(json.dumps({"ok": True, "user": user, "share": share, "users": sorted(users)}))
        return 0

    if op == "share-del":
        if not args or not SHARE_RE.match(args[0]) or args[0] not in data["shares"]:
            print(json.dumps({"error": "no such share"}))
            return 2
        share = args[0]
        if share == "homelab":
            print(json.dumps({"error": "homelab is the main share — not removable here"}))
            return 2
        data["shares"].pop(share, None)
        save(data)
        render(data)
        print(json.dumps({"ok": True, "share": share, "removed": True}))
        return 0

    if op == "share-add":
        if len(args) < 2 or not SHARE_RE.match(args[0]):
            print(json.dumps({"error": "usage: share-add <share> <subdir> [ro]"}))
            return 2
        share, subdir = args[0], args[1]
        target = os.path.realpath(os.path.join(BASE, subdir))
        if not target.startswith(BASE + "/"):
            print(json.dumps({"error": "path must be under /workspace"}))
            return 2
        os.makedirs(target, exist_ok=True)
        os.chown(target, 1000, 1000)
        data["shares"][share] = {"path": target, "users": [], "writable": not (len(args) > 2 and args[2] == "ro"),
                                 "comment": f"{share} (created by dashboard)"}
        save(data)
        render(data)
        print(json.dumps({"ok": True, "share": share, "path": target}))
        return 0

    print(json.dumps({"error": f"unknown op: {op}"}))
    return 2


if __name__ == "__main__":
    sys.exit(main())