# homelab-dashboard

A small self-hosted status dashboard for a home network: every service checked on a
fixed interval, 24-hour uptime history, latency graphs, Proxmox node and guest metrics,
and an event log of state changes.

Python **standard library only** — one process, no dependencies to install, no
influxdb/grafana/exporter stack. It reads one JSON file to know what to watch.

```
┌ services ───────────────────────────────────────────────────────────────────────┐
│ state  service        host          latency          24h uptime        %        │
│  UP    Router         192.168.1.1   ╱╲`╱  2 ms      ███▉▉██▉██▉▉█▉    100%     │
│  UP    pve            192.168.1.10  ▁▂▃▂  19 ms     █████████████    100%     │
│  DOWN  TV box         192.168.1.30  —      no reply  ▉▉█▉▁▁▁▁▉▉▉▉     41%     │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## Features

- **Checks** — HTTP (with expected status codes) or TCP, fanned out concurrently with
  short timeouts so one dead host cannot stall a round.
- **Background sampler** — checks run every 20 s in a daemon thread and persist to
  `data/metrics.json`; history keeps building whether or not a browser is open.
- **Uptime** — hourly buckets kept for 26 hours: a 24-hour percentage per service and a
  per-hour bar graph in the UI.
- **Latency** — last 30 samples per service, drawn as an SVG sparkline with a dot on the
  latest reading (failed checks break the line instead of plotting as zero).
- **Events** — only transitions are logged: a service going down and coming back (with
  outage duration). Restarts never re-send or lose history.
- **Proxmox** (optional) — read-only API token gives node CPU/memory/disk, a CPU
  sparkline, and every LXC/VM with state, CPU, memory and uptime. New guests appear
  automatically. Without a token the section is hidden.
- **A page in the "Cyber TUI" house style** — dark terminal look, cyan + magenta accents,
  JetBrains Mono, responsive from desktop to phone. No framework, no build step.

## Quick start

```bash
cp services.example.json services.json     # list what you want to watch
python3 server.py                          # http://localhost:8090
```

Open <http://localhost:8090>. There is nothing to install; Python 3.9+ is enough.

- `PORT` — listen port (default `8090`).
- `SAMPLE_INTERVAL` — seconds between checks (default `20`).

Edit `services.json` while it runs — it is re-read on every sample, no restart needed.

## Configuration: `services.json`

```json
{
  "site": { "name": "homelab", "subtitle": "192.168.1.0/24", "owner": "" },
  "groups": [ { "id": "core", "label": "Core" } ],
  "services": [
    {
      "id": "webapp",
      "name": "Web app",
      "desc": "Login-gated app",
      "group": "apps",
      "host": "192.168.1.20:8080",
      "url": "http://192.168.1.20:8080",
      "check": { "kind": "http", "url": "http://192.168.1.20:8080/", "expect": [200, 401, 403] }
    }
  ]
}
```

| Field | Meaning |
|---|---|
| `id` | stable slug; also the history key. Don't reuse one for a different host. |
| `group` | must match an `id` in `groups`, or the row is hidden |
| `host` | shown in the table |
| `url` | where a click goes; `""` makes the row unlinked |
| `check.kind` | `http` (needs `url`, optional `expect[]`), `tcp` (needs `port`), `none` |
| `enabled` | `false` hides an entry without deleting it |

**Check kinds, briefly:** prefer `http` wherever the service has an HTTP surface — it
proves the app answers. Expect `401`/`403` for anything behind a login. Use `tcp` only
for SSH or devices with no HTTP surface; it only proves the port is open. Self-signed
TLS is fine — the checker does not verify certificates.

> Add a matching row for the dashboard itself with an `http` check against
> `http://127.0.0.1:8090/health` — checking yourself through the LAN address is a
> circular test.

## Proxmox metrics (optional)

Create a dedicated read-only user and token in Proxmox:

1. **Datacenter → Permissions → Users → Add** — user `dashboard`, realm `Proxmox VE
   authentication server`.
2. **Datacenter → Permissions → Add** — path `/`, role `PVEAuditor`, user `dashboard@pve`.
3. **Datacenter → Permissions → API Tokens → Add** — user `dashboard@pve`, any token ID,
   **untick Privilege Separation**.
4. Copy the secret (shown once). The full string is `user@realm!tokenid=secret`.

Put it in `/etc/homelab-dashboard.env` (chmod 600), not in this repo:

```env
PVE_TOKEN=dashboard@pve!token-id=00000000-0000-0000-0000-000000000000
PVE_HOST=192.168.1.10:8006
PVE_NODE=pve
```

## Run it as a service

```bash
sudo cp homelab-dashboard.service /etc/systemd/system/   # edit paths inside first
sudo systemctl enable --now homelab-dashboard
journalctl -u homelab-dashboard -f
```

## HTTP API

| Endpoint | Returns |
|---|---|
| `GET /api/status` | the sampler's snapshot: services (state, ms, samples, hours, uptime, avg), proxmox, events, summary |
| `GET /api/system` | host vitals for the machine running the dashboard (uptime, load, memory, disk) |
| `GET /health` | `{"ok": true}` |

The page polls `/api/status` every 10 s; `/api/status` serves the cached snapshot and only
re-checks if it is older than three intervals, so refreshing the page does not multiply
load on the hosts being watched.

## Files

```
server.py              stdlib ThreadingHTTPServer + sampler (checks, history, Proxmox)
static/index.html      page shell
static/styles.css      house style: tokens, panels, badges, tables, meters
static/app.js          fetch/poll, tables, sparklines, uptime bars, events
services.example.json  example registry (copy to services.json)
dashboard.env.example  Proxmox token / host / node (copy to /etc/homelab-dashboard.env)
homelab-dashboard.service  systemd unit template
data/metrics.json      runtime history (created automatically; don't commit)
```

## Notes

- **One palette, taken from [cyber-tui-templates](https://github.com/NetworkJess/cyber-tui-templates).**
- Static files are served with `Cache-Control: no-cache`; when you edit them, bump the
  `?v=` on the `<link>`/`<script>` URLs in `index.html`. Browsers otherwise mix an old
  script with new HTML and the page looks broken while every request returns 200.
- The server binds `0.0.0.0` so other machines on the LAN can reach it; put it behind
  your own auth or firewall if it should not be open.
- Companion piece: a separate alerts script on the same `metrics.json` can push
  down/recovery events to a phone (e.g. ntfy).

## Licence

MIT — see [LICENSE](LICENSE).


---

## Current state (2026-12-18)

**Three doors, three identities**

| door | who | gate |
|---|---|---|
| LAN / tailnet, full board | admin | scrypt password (`DASHBOARD_PASSWORD_HASH`), HttpOnly `hl_session` cookie, 12 h |
| tailnet auto-login | admin | `Tailscale-User-Login` header, trusted **only** from loopback |
| `https://cmd.example.com/m/` | mobile | bearer token on `/m/status`, 7 fixed action verbs; trimmed UI + own manifest/SW |

Public paths: `/login`, `/health`, `/m*`, `/manifest.json`, the icons. Everything
else requires a session. Sessions are persisted (sha256 → expiry) in
`/var/lib/homelab-dashboard/sessions.json`, so a restart no longer logs you out.

**Panels** — status strip · `// SERVICES` (cards with spark + 24 h bars) ·
`// DEVICES` (10 hosts, click to their web UI) · `// PEOPLE` (accounts, sudo, keys,
purpose, drift + `apply drift`) · `// METRICS` (per-host cpu/mem/disk/net/updates,
from Beszel) · `// DOCKER` (containers on the metrics host) · `// POWER` (iRMC +
gamesbox) · `// SMB` (accounts + shares) · rail: `// ACTIVITY`, `// DISKS`,
`// IMAGE` (SD-card download), `// ACTIONS`, `// ACCESS` (web SSH terminal).

**Read-only network calls never block a request.** Proxmox (`pve_loop`, 15 s),
physical disks (`disks/list` runs smartctl per drive, 2-min cache) and Beszel
metrics (`:8097`, 20 s) all run on their own thread and are served from cache with
an `age`; stale data is labelled, never presented as live. That is why the board
kept answering on the night pve-main froze — and why the earlier version did not.

**API**: `/api/status` (registry + proxmox + people + ansible + samba + metrics +
image), `/api/system` (disks, access, sshterm, physical), `/api/apply-drift`,
`/api/drift-check`, `/api/samba`, `/api/image/<name>`, `/api/openrouter`, `/health`.

**Every write goes through a fixed-argument wrapper** on a sudoers allowlist —
`lab-apply`, `lab-drift`, `lab-samba` — invoked with argv only, never a shell
string, and each call appends to the audit log the `// ACTIONS` rail shows.

**Assets are versioned** (`?v=N`) because a cached `app.js` against new HTML looks
exactly like a broken server.
