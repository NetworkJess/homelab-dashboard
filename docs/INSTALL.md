# Fresh install

A complete walk-through. It assumes nothing is installed yet and that you are
willing to edit two or three files with your own values. Total: about two hours,
most of it waiting for the Pi to write an image.

Ports and names are consistent, so if you follow the pattern you can run every
command as written and just substitute your own subnet/hostnames.

---

## 0. Decide these first

Write them down; they appear in several places.

| value | example | notes |
|---|---|---|
| LAN subnet | `192.168.1.0/24` | all examples use this |
| Pi address | `192.168.1.50` | **give it a DHCP reservation** — every unit and the router's watchdog assume it |
| hypervisor | `192.168.1.10` | Proxmox, optional |
| dashboard port | `8090` | |
| service user | `homelab` | the account every daemon runs as |
| your login | `admin` | humans; keep it separate from the service user |
| ntfy topic | `my-lab-CHANGEME` | your alert channel (public by default — treat it as such) |

**Ports used:** 8090 dashboard · 8091 console · 8083 logs (Docker host) ·
8787 spend proxy · 8792 wake relay · 8794 game-box control · 8795 IPMI power ·
8800 web terminal · 8095 metrics hub · 8097 metrics bridge · 45876 metrics agent.

---

## 1. The Pi (the box that stays up)

The dashboard's job is to tell you what is broken. Running it on the hypervisor
means it dies at exactly the moment you need it.

1. **Raspberry Pi OS Lite 64-bit**, no desktop. 2 GB RAM is plenty; a 3B+ works.
2. Image the card — `pi/prepare-card.sh` can pre-set hostname, SSH and a static
   profile before first boot, or use Raspberry Pi Imager's preseed.
3. **Wired ethernet.** Wake-on-LAN and broadcast relays do not work over the AP.
4. Reserve its address on the router, then confirm:

```bash
ssh pi@192.168.1.50 'hostname; ip -4 -br addr show eth0'
```

---

## 2. Provision the monitor

From the repo, on a machine that can reach the Pi:

```bash
rsync -a pi/ pi@192.168.1.50:/tmp/pi-install/
ssh pi@192.168.1.50 'sudo bash /tmp/pi-install/provision.sh'
```

That installs the service user, `/opt/homelab`, the units and timers, and starts
the dashboard on `:8090`. Then create the secret files **by hand** (never in the
repo), all `chmod 600 root`:

```bash
sudo tee /etc/homelab-dashboard.env >/dev/null <<'EOF'
# Proxmox read-only API token, optional but gives node/guest metrics
PVE_HOST=192.168.1.10:8006
PVE_NODE=pve
PVE_TOKEN=dashboard@pve!token-id=00000000-0000-0000-0000-000000000000
EOF

sudo tee /etc/homelab-alerts.env >/dev/null <<'EOF'
NTFY_TOPIC=my-lab-CHANGEME
EOF
```

Create the Proxmox token with **Datacenter → Permissions → API Tokens**, role
`PVEAuditor` (read-only — it can never start or stop anything).

---

## 3. Tell it what to watch

```bash
sudo -u homelab cp /opt/homelab/dashboard/services.example.json \
                   /opt/homelab/dashboard/services.json
sudo -u homelab "$EDITOR" /opt/homelab/dashboard/services.json
sudo systemctl restart homelab-dashboard
```

One object per thing you care about:

```json
{ "id": "jellyfin", "name": "Jellyfin", "group": "media",
  "host": "192.168.1.122:8096", "url": "http://192.168.1.122:8096",
  "check": { "kind": "http", "url": "http://192.168.1.122:8096/health", "expect": [200] },
  "kind": "service" }
```

- `check.kind` is `http` (needs `url`) or `tcp` (needs `port`).
- `kind: "device"` renders in the hosts grid instead of the service cards;
  `ssh: "root"` puts it in the ACCESS list.
- `quiet: true` records events but never pages — use it for things that are
  *supposed* to be off (a parked media CT, a TV box that sleeps).

---

## 4. Put a door on it

**Admin password** (LAN + tailnet):

```bash
sudo -u homelab python3 /opt/homelab/dashboard/server.py --passwd
# prints DASHBOARD_PASSWORD_HASH=… → append that line to /etc/homelab-dashboard.env
sudo systemctl restart homelab-dashboard
```

**Mobile token** (for the trimmed `/m/` view, if you expose it):

```bash
sudo -u homelab python3 /opt/homelab/dashboard/server.py --token-add phone
```

Tokens are stored hashed; `--token-list` shows labels and last use, `--token-rm`
revokes. The mobile view can only trigger seven fixed verbs — it cannot touch the
registry or the filesystem.

---

## 5. Alerts

```bash
sudo systemctl enable --now homelab-alerts.timer
sudo -u homelab bash -c 'set -a; . /etc/homelab-alerts.env; set +a; \
  python3 /opt/homelab/alerts/alerts.py --test'
```

You should get one push. If you don't, the topic is wrong — that is the only
failure mode.

The service runs as `homelab`, so it cannot read `/etc/homelab-dashboard.env`
unless systemd injects it. The shipped unit does that with `EnvironmentFile=`;
don't remove it, or the Proxmox half of alerting silently stops working.

---

## 6. Remote access (pick what you need)

**Tailnet only** — simplest, no public exposure:

```bash
sudo tailscale up --hostname=pi-monitor
sudo tailscale serve --bg --https=443 http://127.0.0.1:8090
sudo tailscale serve --bg --https=8443 http://127.0.0.1:8800   # web terminal
```

The dashboard auto-logs-in a tailnet identity **only** when the request arrives on
loopback, i.e. via `tailscale serve`. A request from a LAN client that spoofs the
`Tailscale-User-Login` header is rejected.

**Public mobile door** — Cloudflare Tunnel, path-limited:

```
cloudflared tunnel route:  cmd.example.com  →  http://127.0.0.1:8090   (path /m)
```

Only `/m…` is routed; everything else returns 404 at the edge. The trimmed view is
gated by the bearer token from step 4. Never publish the web terminal this way.

---

## 7. Accounts: inventory, then desired state

Read-only inventory first — it shows you what exists before you change anything:

```bash
sudo install -m 755 people/collect.py people/remote_probe.py people/accounts.yml \
     /opt/homelab/people/
sudo install -m 644 people/people-collect.service /etc/systemd/system/
sudo systemctl enable --now people-collect.timer
```

Edit the `HOSTS` list at the top of `collect.py` first — each host needs the Pi's
public key in `/root/.ssh/authorized_keys`. The panel then shows accounts, sudo
rights, key counts and (from `accounts.yml`) what each one is *for*.

Then make it declarative:

```bash
sudo mkdir -p /opt/homelab/ansible && sudo cp -r ansible/* /opt/homelab/ansible/
sudo install -m 755 pi/bin/lab-apply pi/bin/lab-drift /usr/local/bin/
sudo install -m 440 samba/../pi/sudoers/90-lab-apply /etc/sudoers.d/
```

`inventory.yml` declares accounts **per host** — deliberately, because the same
name is often a different kind of account on different machines.

```bash
cd /opt/homelab/ansible && sudo ansible-playbook -i inventory.yml users.yml --check
```

`--check` shows drift; the dashboard's **apply drift** button runs the same play
for real, through a fixed-argument wrapper on the sudoers allowlist, and appends
the outcome to the audit log.

---

## 8. SMB accounts and shares (optional)

Only if the dashboard is also the SMB file server's neighbour.

```bash
# on the SMB host
sudo install -m 755 samba/samba-manage.py /opt/homelab/samba/manage.py
sudo mkdir -p /etc/samba/shares.d
# smb.conf: include = /etc/samba/shares.conf     (one rendered file — see GOTCHAS)
sudo python3 /opt/homelab/samba/manage.py render

# on the Pi
sudo install -m 755 samba/lab-samba /usr/local/bin/lab-samba
sudo install -m 440 samba/90-lab-samba /etc/sudoers.d/lab-samba
```

`/etc/samba/shares.json` is the registry; `shares.conf` is rendered from it. The
dashboard creates accounts, rotates passwords (shown once), creates shares and
grants access — all through `lab-samba`, which accepts a fixed set of verbs.

---

## 9. Watch the watcher

```bash
# on the router (OpenWrt/GL.iNet — BusyBox, no SFTP)
cat router/deadman.sh | ssh root@192.168.1.1 'cat > /root/deadman.sh && chmod +x /root/deadman.sh'
ssh root@192.168.1.1 "sed -i 's|^NTFY_TOPIC=.*|NTFY_TOPIC=\"my-lab-CHANGEME\"|' /root/deadman.sh"
ssh root@192.168.1.1 'grep -q deadman /etc/crontabs/root || printf "*/5 * * * * /root/deadman.sh\n" >> /etc/crontabs/root'
ssh root@192.168.1.1 '/etc/init.d/cron restart'
```

Test it properly: stop the dashboard, wait six minutes, expect a **DOWN** push and
a line in `/tmp/deadman.log`; start it again, expect **back**.

A whole-house power cut still takes the router with it. If you want that covered,
ping a free healthchecks.io check from the Pi every five minutes — silence from
outside is the only signal that survives both machines going dark.

---

## 10. Disk health

```bash
sudo bash smart/install-smart-report.sh --topic my-lab-CHANGEME
```

Weekly **and** 15 minutes after every boot (`Persistent=true` covers missed runs,
but a box that is usually off at 03:15 needs the boot trigger).

---

## 11. Per-host metrics (optional, needs a Docker host for the panel)

```bash
# on each host
sudo bash beszel/install-agent.sh <token-from-the-hub>   # binary, no Docker needed
# on the Docker host only: the DB→JSON bridge for the dashboard panel
sudo install -m 755 beszel/beszel-metrics.py /opt/beszel/
sudo install -m 644 beszel/beszel-metrics.service /etc/systemd/system/
sudo systemctl enable --now beszel-metrics
```

Set `METRICS_URL` in `/etc/homelab-dashboard.env` to the bridge
(`http://192.168.1.122:8097/metrics`). The panel degrades to "stale" rather than
blanking if the bridge is down.

---

## 12. Backups and the flashable image

```bash
sudo install -m 755 pi/bin/backup-to-share.sh pi/bin/restore-from-share.sh pi/bin/image-card.sh \
     /opt/homelab/bin/
sudo install -m 644 pi/systemd/homelab-backup.service pi/systemd/homelab-backup.timer \
     /etc/systemd/system/
sudo systemctl enable --now homelab-backup.timer
```

`image-card.sh` streams the whole card off over ssh and compresses it; the
dashboard's `// IMAGE` rail then offers it as a download. **Shrink it on a machine
with loop devices** (`pishrink.sh`) so it flashes to any card and expands on first
boot — a container usually cannot do this.

---

## 13. Check your work

```bash
curl -s localhost:8090/health          # {"ok":true}
curl -s localhost:8090/api/status | head -c 300   # needs a session cookie
systemctl list-timers --all | grep -E 'homelab|people|ansible'
```

Then open the board: every row green except the things you *know* are off, the
`// PEOPLE` legend reading `drift: converged`, and one row per host in
`// METRICS`.
