# pi-dashboard — the homelab monitor, moved off Proxmox

The dashboard's job is to tell you what is broken. Running it on `.120` means it
lives *inside* the thing it watches: reboot `pve-main` and the map goes dark at
exactly the moment you want it. This bundle moves the light, always-on services
onto a **Raspberry Pi 3B+ (wired)** and leaves the heavy stuff (Jellyfin, \*arr,
qBittorrent) on the media CT.

| What | Port | Why it moves |
|---|---|---|
| `homelab-dashboard` | 8090 | must survive a Proxmox reboot |
| `console` | 8091 | reads the dashboard, same reasoning |
| `openrouter-stats` | 8787 | tiny polling proxy, still private |
| `wake-api` (gamesbox relay) | 8792 | needs **broadcast on the wired segment** — a Pi on the switch does this better than a VM |
| `homelab-alerts` (timer) | — | reads dashboard data, pushes to ntfy |

Everything here is stdlib Python. No database, no Docker, no Node.

---

## 1. Image the card

- **Raspberry Pi OS Lite (64-bit)**, Bookworm or later — no desktop.
- Hostname `pi-monitor`, user `pi` (or `admin`), **enable SSH**, set a key.
- First boot on the wired switch, then in the GL.iNet admin UI give it a
  **static DHCP reservation** so the registry never has to be edited twice.
- Optional but recommended: boot from a USB SSD instead of the SD card. The
  bundle already keeps the 20-second sampler on tmpfs, so a card survives —
  an SSD just survives *brownouts* better.

## 1b. Preset the card (no monitor, no keyboard)

`prepare-card.sh` writes everything onto the card *before first boot*: enables SSH,
creates the user with a SHA-512 hashed password, sets the hostname on the ext4
rootfs, and optionally a static NetworkManager address.

```bash
./prepare-card.sh --device /dev/sdb --hostname pi-monitor            # DHCP + SSH
./prepare-card.sh --device /dev/sdb --hostname pi-monitor \
                  --ip 192.168.1.50/24 --gw 192.168.1.1             # static
```

It prompts for the password with `read -s` (never in shell history, never printed).
Find the device with `lsblk -o NAME,SIZE,FSTYPE,LABEL,MODEL` — if udisks has the
card auto-mounted, pass `--boot /media/$USER/bootfs --root /mnt/pi-root` instead
and mount the ext4 partition yourself.

Resulting files: `ssh`, `userconf.txt` on bootfs; `/etc/hostname`, `/etc/hosts`,
`/etc/NetworkManager/system-connections/eth0-static.nmconnection` on rootfs.

## 2. Install

On the Pi:

```bash
curl -O http://192.168.1.120:8088/pi-dashboard/pi-dashboard.tar.gz
tar xzf pi-dashboard.tar.gz && cd pi-dashboard
sudo ./provision.sh
```

The script installs python3/rsync/cifs-utils, creates the `homelab` system user,
copies the services to `/opt/homelab`, puts `data/` on tmpfs (flushed to
`/var/lib/homelab-dashboard/data` every 30 min), installs and starts the units,
and smoke-tests all four ports.

## 3. Secrets (do this once, by hand)

These are **not** in the tarball on purpose — the DevEnv preview server on `:8088`
speaks plain HTTP, so a bundle carrying the Proxmox token would hand it to anyone
on the LAN. Ask Vesper to `scp` them, or paste them yourself:

| File | Contents |
|---|---|
| `/etc/homelab-dashboard.env` | `PVE_HOST=192.168.1.10:8006`, `PVE_NODE=pve-main`, `PVE_TOKEN=dashboard@pve!homelab-dash=…` |
| `/etc/homelab-openrouter.env` | `OPENROUTER_API_KEY=…` (management key) |
| `/etc/homelab-alerts.env` | `NTFY_SERVER=…`, `NTFY_TOPIC=…`, `ALERT_MEM_PCT=…`, `ALERT_DISK_PCT=…` |

All three `chmod 600`, then `systemctl restart homelab-dashboard openrouter-stats`.

## 4. Cutover

1. `sudo /opt/homelab/bin/set-host.sh <pi-ip>` — rewrites the dashboard's own row
   in `services.json` so the map points at the Pi.
2. Check `http://<pi-ip>:8090` — 20/20 services up, OpenRouter panel present.
3. On `.120`: `systemctl disable --now homelab-dashboard console openrouter-stats wake-api homelab-alerts.timer`
   (stop, don't delete — keep the copies for a week).
4. Update `services.json` on the share: `dashboard`, `console`, `openrouter`
   hosts → `<pi-ip>`; leave everything else alone. The Pi's 5-minute sync timer
   will pick the edit up and restart itself.

## 5. The SMB mount (optional, deliberately read-only)

```bash
# /etc/homelab-smb.cred  (chmod 600)
username=admin
password=…
# /etc/fstab
//192.168.1.120/homelab /mnt/homelab cifs ro,nofail,vers=3.0,credentials=/etc/homelab-smb.cred,uid=root,gid=root,file_mode=0644,dir_mode=0755 0 0
```

`homelab-sync.timer` then rsyncs `DevEnv/dashboard` → `/opt/homelab/dashboard`
every 5 minutes and restarts the service only when something changed, re-applying
the private OpenRouter overlay after each sync.

**Why read-only and never executed from the share:** the share is exported by
`.120`, a VM on `pve-main`. Executing the dashboard off it would put the
dependency straight back — and rewriting `metrics.json` every 20 s over CIFS
occasionally stalls. With this layout a missing share costs you nothing: the Pi
runs its last good copy and keeps monitoring.

## What stays on `.120`

Samba, the Tailscale publisher (`socat` → `homelab.example-tailnet.ts.net`), the
DevEnv preview server, and the Hermes webapp proxy. Moving those buys nothing —
they are either storage or tied to the tailnet.

## Files

```
provision.sh              one-shot install/update
bin/flush-data.sh         tmpfs ⇄ disk metrics
bin/sync-from-share.sh    read-only SMB pull + restart on change
bin/set-host.sh           point the registry row at this host
systemd/                  units + timers
payload/                  the actual services (dashboard, console, openrouter-stats, alerts, wake-api)
```


---

## Current state (2026-12-18): everything that runs on the Pi

| unit | port | job |
|---|---|---|
| `homelab-dashboard` | 8090 | the board; `NoNewPrivileges=no` (it needs sudo for the wrappers) |
| `console` | 8091 | 480×360 page, feed, archive browser |
| `openrouter-stats` | 8787 | spend proxy |
| `wake-api` | 8792 | WoL relay for gamesbox (wired segment) |
| `gamesbox-ctl` | 8794 | wake/suspend/reboot/poweroff over ssh |
| `irmc-ctl` | 8795 | IPMI power for pve-main |
| `sshterm` (gotty) | 8800 | web SSH terminal — **`--permit-write`**, one process only |
| `cloudflared` | — | tunnel for `cmd.example.com/m` |
| `beszel-agent` | 45876 | host metrics → hub |

| timer | cadence | job |
|---|---|---|
| `homelab-alerts` | 20 s | service/guest/node alerts → ntfy |
| `homelab-flush` | 30 min | tmpfs metrics → `/var/lib/homelab-dashboard` |
| `homelab-sync` | 5 min | `DevEnv` → `/opt/homelab`, re-apply private overlays |
| `homelab-backup` | 03:30 | rsync `/opt/homelab` + env files to the share, keep 14 |
| `people-collect` | 15 min | account inventory |
| `ansible-drift` | 1 h | `users.yml --check` → drift JSON |
| `pitime-save` | 10 min | save the clock (no RTC on a 3B+; restore at boot) |

Not on the Pi: `beszel` hub + `beszel-metrics` bridge and Dozzle run on the media CT
(104); SMART runs on pve-main; the dead-man's switch runs on the router.

## Gotchas found the hard way

- **`NoNewPrivileges=yes` blocks `sudo` outright** ("the no new privileges flag is
  set") — the dashboard needs it off to reach its wrappers.
- **gotty is read-only without `--permit-write`**, and exactly **one** `gotty`
  process may hold :8800; a stray instance from a manual test made logins fail with
  the right password.
- **The card has no RTC**: Pi OS *masks* `fake-hwclock`, so time jumped after every
  power cut until NTP caught up. Replaced with `pitime-restore`/`pitime-save`.
- **Imaging needs loop devices**, which this LXC does not have — `pishrink` must run
  on pve (or a desktop).
