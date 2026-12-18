#!/usr/bin/env python3
"""Weekly SMART scan for pve-main.

Reads every physical disk with `smartctl -aj`, logs one line per disk, and pushes
to ntfy **only when something looks wrong** — a monitoring job that pages on
"all good" trains you to ignore it.

What counts as wrong:
  ATA   smart_status.passed == false
        attributes 5 (reallocated), 196 (realloc events), 197 (pending),
        198 (uncorrectable), 199 (UDMA CRC) with a non-zero raw value
  NVMe  critical_warning != 0, media_errors > 0, percentage_used >= 95

Usage:
  smart-report.py            scan and report
  smart-report.py --test     send a test notification and exit
  smart-report.py --dry-run  print what it would send, don't notify
Config: /etc/smart-report.env — NTFY_SERVER (default https://ntfy.sh), NTFY_TOPIC.
"""
import glob
import json
import os
import subprocess
import sys
import time
import urllib.request

ENV = "/etc/smart-report.env"
LOG = "/var/log/smart-report.log"
ATA_CRITICAL = {5: "reallocated sectors", 196: "reallocation events", 197: "pending sectors",
                198: "uncorrectable sectors", 199: "UDMA CRC errors"}


def load_env():
    try:
        for line in open(ENV):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


def log(msg):
    line = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}"
    print(line)
    try:
        with open(LOG, "a") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def notify(title, body, priority=4):
    topic = os.environ.get("NTFY_TOPIC")
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    if not topic or os.environ.get("SMART_DRY_RUN") == "1":
        print(f"[dry-run] would push: {title} — {body}")
        return False
    req = urllib.request.Request(f"{server}/{topic}", data=body.encode(), method="POST")
    req.add_header("Title", title)
    req.add_header("Priority", str(priority))
    req.add_header("Tags", "floppy_disk,warning")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return 200 <= r.status < 300
    except Exception as exc:  # noqa: BLE001
        log(f"notify failed: {exc}")
        return False


def disks():
    found = sorted(glob.glob("/dev/sd?") + glob.glob("/dev/nvme?n1"))
    return [d for d in found if not os.path.islink(d)]


def inspect(dev):
    """Return (verdict_text, [problems]) for one disk."""
    try:
        raw = subprocess.run(["smartctl", "-aj", dev], capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        return None, ["smartctl not installed"]
    except subprocess.TimeoutExpired:
        return None, [f"{dev}: smartctl timed out"]
    try:
        d = json.loads(raw.stdout or "{}")
    except ValueError:
        return None, [f"{dev}: unreadable SMART output"]

    if d.get("smartctl", {}).get("exit_status", 0) & 0x02:
        return None, [f"{dev}: SMART command failed (drive not answering)"]

    problems = []
    model = (d.get("model_name") or d.get("device", {}).get("name") or dev).strip()
    passed = (d.get("smart_status") or {}).get("passed")
    if passed is False:
        problems.append(f"{dev} ({model}): SMART health FAILED")

    table = (d.get("ata_smart_attributes") or {}).get("table") or []
    for row in table:
        sid = row.get("id")
        if sid in ATA_CRITICAL:
            rawv = row.get("raw", {}).get("value")
            if isinstance(rawv, int) and rawv > 0:
                problems.append(f"{dev} ({model}): {ATA_CRITICAL[sid]} = {rawv}")

    nv = d.get("nvme_smart_health_information_log") or {}
    if nv:
        if nv.get("critical_warning"):
            problems.append(f"{dev} ({model}): NVMe critical warning {nv['critical_warning']}")
        if (nv.get("media_errors") or 0) > 0:
            problems.append(f"{dev} ({model}): media errors {nv['media_errors']}")
        if (nv.get("percentage_used") or 0) >= 95:
            problems.append(f"{dev} ({model}): {nv['percentage_used']}% endurance used")

    used = (nv.get("percentage_used") if nv else None)
    summary = f"{dev} {model} health={'PASSED' if passed else 'FAILED or unknown'}"
    if used is not None:
        summary += f" endurance={used}%"
    return summary, problems


def main():
    load_env()
    if "--test" in sys.argv:
        ok = notify("homelab: SMART test", "SMART scanning is wired up on pve-main.", priority=3)
        print("test notification sent" if ok else "test notification FAILED")
        return 0 if ok else 1
    if "--dry-run" in sys.argv:
        os.environ["SMART_DRY_RUN"] = "1"

    devs = disks()
    if not devs:
        log("no disks found")
        return 0

    all_problems = []
    for dev in devs:
        summary, problems = inspect(dev)
        if summary:
            log(summary)
        all_problems.extend(problems)

    if all_problems:
        log("PROBLEM: " + "; ".join(all_problems))
        notify("homelab: SMART warning on pve-main", "; ".join(all_problems)[:900], priority=4)
    else:
        log(f"all {len(devs)} disks OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())