# irmc — power control for pve-main

    GET /health  {"ok": bool, "configured": bool}
    GET /status  {"power": "on"|"off"|"unknown", "raw": "..."}
    GET /on      chassis power on
    GET /off     graceful ACPI shutdown   (?hard=1 for a hard off)
    GET /cycle   power cycle

    pi-monitor:8795   systemd irmc-ctl

The iRMC S3 in this server is too old for Redfish (`/redfish/v1/` → 404, and its TLS
is retired), so the working path is **IPMI over LAN** — `ipmitool -I lanplus`, UDP
623. The password goes in via `-E`/`IPMI_PASSWORD` so it never appears in `ps`;
credentials live in `/etc/homelab-irmc.env` (600).

This is the most destructive control in the lab, so it only ever runs one of four
fixed ipmitool verbs, and every one is written to the audit log.

## Related setting

`ipmitool chassis policy always-on` — without it the server stays **off** after any
power interruption (the default is `always-off`, which cost a whole night).
