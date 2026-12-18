# homelab alerts

Push notifications for the lab, on the same `metrics.json` history the dashboard
already writes. No agent to install on hosts: a systemd timer on `dev-homelab`
(`.120`) runs `alerts.py` every 20 seconds and sends anything new to
[ntfy](https://ntfy.sh) — an app on your phone, a web page, or a self-hosted server.

## What triggers an alert

| Source | When | Priority |
|---|---|---|
| Service events | a service in the dashboard's event log goes `down` or comes back `up` (with how long it was out) | down = 4 (urgent), up = 3 |
| Proxmox guests | a guest moves away from `running`, or comes back | stop = 4, start = 3 |
| Node thresholds | `pve-main` memory or disk reaches `ALERT_MEM_PCT` / `ALERT_DISK_PCT` (default 90%), once per crossing | 3 |

First run (no state file) records the current events/guest states without sending —
no history replay. Every notified event is remembered in `state.json`, so restarts
never double-send.

## Files

```
alerts.py             the notifier (stdlib only)
alerts.service        oneshot systemd service
alerts.timer          every 20s: OnBootSec=60s, OnUnitActiveSec=20s
alerts.env.example    NTFY_SERVER / NTFY_TOPIC / thresholds — copy to /etc/homelab-alerts.env (chmod 600)
```

Runs **on the Pi** (`pi-monitor`, `.50`) from `/opt/homelab/alerts/`; the source is this
folder. It also reads `/etc/homelab-dashboard.env` for the Proxmox token — one token, one
place, injected by systemd (`EnvironmentFile=`) because the file is `600 root` and the
service runs as `homelab`.

## Set it up on your phone

1. Install the **ntfy** app (Android: Play Store/F-Droid, iOS: App Store) — or just open
   `https://ntfy.sh/<your-topic>` in a browser.
2. Subscribe to the topic in `/etc/homelab-alerts.env`. Use a long random topic name —
   public ntfy topics are readable by anyone who guesses them.
3. Test: `sudo -u homelab bash -c 'set -a; . /etc/homelab-alerts.env; set +a; python3 /opt/homelab/alerts/alerts.py --test'`

## Commands

```bash
alerts.py            # normal run (the timer does this)
alerts.py --test     # send one test notification
alerts.py --dry-run  # print what would be sent; send nothing
journalctl -u homelab-alerts.service -n 20 --no-pager   # see recent runs
systemctl list-timers homelab-alerts.timer              # next run time
```
