#!/usr/bin/env python3
"""ansible-drift — run users.yml in --check mode and summarise what would change.

Writes /var/lib/homelab-dashboard/ansible.json for the dashboard's PEOPLE panel:
"3 hosts · drift on 1" is a much better signal than reading a play recap by hand.

Read-only: --check, so nothing is modified on any host.
"""
import json
import os
import subprocess
import time

ANSIBLE_DIR = os.environ.get("ANSIBLE_DIR", "/opt/homelab/ansible")
OUT = os.environ.get("DRIFT_OUT", "/var/lib/homelab-dashboard/ansible.json")


def main():
    env = dict(os.environ, ANSIBLE_STDOUT_CALLBACK="json", ANSIBLE_NOCOLOR="1")
    try:
        r = subprocess.run(
            ["ansible-playbook", "-i", "inventory.yml", "users.yml", "--check"],
            cwd=ANSIBLE_DIR, capture_output=True, text=True, timeout=300, env=env)
    except subprocess.TimeoutExpired:
        payload = {"generated": time.time(), "error": "ansible-playbook timed out (300 s)"}
    else:
        try:
            data = json.loads(r.stdout or "{}")
        except ValueError:
            payload = {"generated": time.time(),
                       "error": (r.stderr or r.stdout or "no output").strip()[-300:]}
        else:
            stats = data.get("stats") or {}
            hosts = []
            for host, s in sorted(stats.items()):
                hosts.append({
                    "host": host,
                    "changed": s.get("changed", 0),
                    "failed": s.get("failures", 0) + s.get("failed", 0),
                    "unreachable": s.get("unreachable", 0) > 0,
                    "skipped": s.get("skipped", 0),
                })
            details = []
            for play in data.get("plays") or []:
                for task in play.get("tasks") or []:
                    if not task.get("changed"):
                        continue
                    name = (task.get("task") or {}).get("name", "")
                    who = sorted((task.get("hosts") or {}).keys())
                    details.append({"task": name, "hosts": who})
            payload = {"generated": time.time(), "hosts": hosts,
                       "total_changes": sum(h["changed"] for h in hosts),
                       "details": details[:20]}

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(payload, fh, indent=1)
    os.replace(tmp, OUT)
    os.chmod(OUT, 0o644)

    if "error" in payload:
        print("drift: ERROR", payload["error"][:200])
    else:
        drift = [h["host"] for h in payload["hosts"] if h["changed"] or h["unreachable"]]
        print(f"drift: {len(payload['hosts'])} hosts, {payload['total_changes']} pending changes"
              + (f" ({', '.join(drift)})" if drift else " — converged"))


if __name__ == "__main__":
    main()