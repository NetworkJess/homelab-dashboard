# smart — disk health that tells you before the disk does

`smart-report.py` scans every disk with `smartctl -aj`, logs a line per device and
pushes to ntfy **only when something is wrong** — a monitor that pages on "all
good" trains you to ignore it.

    ATA   health FAILED; attrs 5/196/197/198/199 with a non-zero raw value
    NVMe  critical_warning, media_errors, ≥95 % endurance

    smart-report.py            scan now
    smart-report.py --test     send a test push
    smart-report.py --dry-run  print, don't notify

## Schedule

`smart-report.timer`: **15 minutes after every boot** plus weekly Mon 03:15,
`Persistent=true`. The boot trigger is the one that matters — pve-main is usually
off at 03:15, so a weekly-only timer would never fire.

## Install

On the host (needs `smartmontools`):

    sudo bash install-smart-report.sh --topic <ntfy topic>

## What it found

`sdb` (the boot SSD) is healthy — 99 % life, CRC 0 — but its SATA link trained at
3.0 Gb/s instead of 6.0, and the host has 99 unsafe shutdowns. SMART said the drive
is fine; the link is the suspect.
