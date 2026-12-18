# audit — one line per thing the dashboard did

`labaudit.py` appends JSON to `/var/lib/homelab-dashboard/actions.log`:

    {"ts": 1797595153, "action": "irmc.on", "detail": "pve-main power",
     "ok": true, "exit": 0, "out": "Chassis Power Control: Up/On"}

Used by the small control daemons (`irmc-ctl`, `gamesbox-ctl`), by
`ssh-allow.sh` (every terminal open, and every refusal), and by the dashboard
itself for `apply-drift`, `drift-check` and every `samba.*` op. The dashboard's
`// ACTIONS` rail reads it — newest first, 12 entries.

Deployed to `/opt/homelab/bin/labaudit.py` so each daemon can `sys.path.insert` and
import it; failures to log are swallowed, because logging must never break the
action being logged.
