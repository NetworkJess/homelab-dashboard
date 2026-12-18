# homelab-dashboard

A small self-hosted status dashboard for a home network: every service checked on a
fixed interval, 24-hour uptime history, latency sparklines, Proxmox node and guest
metrics, an account inventory, and an event log of state changes.

Python **standard library only** — one process, no dependencies to install, no
influxdb/grafana/exporter stack. It reads one JSON file to know what to watch.

```
┌─ PVE-MAIN ──────────┐ ┌─ SERVICES ─────────┐ ┌─ PEOPLE ────────────────┐
│ 3% cpu · 9% mem     │ │ ● Jellyfin   12ms  │ │ admin  sudo ALL  key    │
│ 2h 49m · 4 guests   │ │ ● Seerr      no ans│ │ svc    nologin          │
└─────────────────────┘ └────────────────────┘ └─────────────────────────┘
```

## Features

- **Checks** — HTTP (with expected status codes) or TCP, fanned out concurrently with
  short timeouts so one dead host cannot stall a round.
- **Background sampler** — checks run every 20 s (`SAMPLE_INTERVAL`) in a daemon thread
  and persist to `data/metrics.json`; history builds whether or not a browser is open.
- **Uptime** — hourly buckets for the last **24 hours**: a percentage per service and a
  per-hour bar in the UI.
- **Latency** — the last **30** samples per service, drawn as an SVG sparkline (a failed
  check breaks the line rather than plotting as zero).
- **Events** — only transitions are logged: down, and back with the outage duration.
  Restarts never re-send or lose history.
- **Proxmox** (optional) — a read-only API token gives node CPU/memory/disk, a CPU
  sparkline and every LXC/VM. Without a token the panel says so instead of vanishing.
- **Access control** — one board, three doors: admin password (LAN/tailnet), tailnet
  identity auto-login (loopback only), and a bearer-token trimmed view for a phone.
- **House style** — terminal look, **magenta ink on near-black with cyan accents**,
  JetBrains Mono, responsive. No framework, no build step.

## Quick start

```bash
cp services.example.json services.json   # list what you want to watch
python3 server.py                        # http://localhost:8090
```

On first start it generates an admin password and prints the path to it
(`/var/lib/homelab-dashboard/initial-password.txt`). Open <http://localhost:8090>,
log in, and change it with:

```bash
python3 server.py --passwd         # prints DASHBOARD_PASSWORD_HASH=…
```

Python 3.9+ is enough. Environment: `PORT` (default `8090`),
`SAMPLE_INTERVAL` (default `20`).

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
| `host` | shown under the name |
| `url` | where a click goes; `""` makes the row unlinked |
| `check.kind` | `http` (needs `url`, optional `expect[]`), `tcp` (needs `port`), `none` |
| `kind` | `"service"` (default) or `"device"` — devices render in the hosts grid |
| `ssh` | username for the ACCESS list (`"root"`, `"admin"`); omit for no terminal |
| `quiet` | `true` = record events but never alert (parked CTs, a sleeping TV box) |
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

The shipped unit sets `NoNewPrivileges=no` on purpose: the board reaches privileged
helpers through sudoers-allowlisted wrappers (see `/docs/INSTALL.md` §7–8). If you
don't use those features you can turn it back on.

## HTTP API

| Endpoint | Returns |
|---|---|
| `GET /api/status` | the sampler's snapshot: services (state, ms, samples, hours, uptime, avg), proxmox, events, summary |
| `GET /api/system` | everything that is polled on demand: host vitals, disks and physical drives, people, ansible drift, samba, metrics, docker, image, access list, sshterm ports |
| `GET /m/status` | trimmed mobile payload (bearer token) |
| `POST /api/apply-drift` | run the allowlisted Ansible wrapper (session + `X-Requested-With`) |
| `POST /api/drift-check` | recompute drift only |
| `POST /api/samba` | create/modify SMB accounts and share membership |
| `GET /api/image/<name>` | download an SD-card image (session) |
| `GET /api/openrouter` | proxied spend metrics, 404 when unconfigured |
| `GET /health` | `{"ok": true}`, public |
| `GET /login` | the login page, public |

`/api/status` serves the cached snapshot and only rebuilds if it is older than three
intervals, so refreshing the page does not multiply load on the hosts being watched.

## Files

```
server.py                   stdlib ThreadingHTTPServer + sampler + auth + panels
static/index.html|app.js|styles.css   the board
static/login.html           login page
static/m/                   trimmed mobile view + its own manifest and service worker
static/icon-*.{png,svg}     app + favicon icons (raster PNG for installability)
services.example.json       example registry (copy to services.json)
dashboard.env.example       Proxmox token / host / node, METRICS_URL
homelab-dashboard.service   systemd unit template
data/metrics.json           runtime history (created automatically; don't commit)
docs/                       install guide, gotchas, this reference
stack/                      the rest of the setup: pi, people, ansible, samba, alerts,
                            router, smart, beszel, irmc, audit
```

## Notes

- **One palette.** Magenta is the ink (`#ff007f`), cyan the accent (`#00f0ff`), defined
  once as `--pri` / `--sec`; the templates repo carries the same tokens.
- Static files are served with `Cache-Control: no-cache`; when you edit them, bump the
  `?v=` on the `<link>`/`<script>` URLs in `index.html`. Browsers otherwise mix an old
  script with new HTML and the page looks broken while every request returns 200.
- The server binds `0.0.0.0`, but everything except `/health`, `/login`, `/m*` and the
  icons requires a session. Put it behind a tailnet or firewall if it should not be
  reachable at all.
- Remote calls (Proxmox, physical disks, Beszel metrics) are polled on their own threads
  and served from cache with an age — a frozen host can never stall a page request.

## Licence

MIT — see [LICENSE](../LICENSE).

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
`// DEVICES` (hosts, click to their web UI) · `// PEOPLE` (accounts, sudo, keys,
purpose, drift + `apply drift`) · `// METRICS` (per-host cpu/mem/disk/net/updates,
from Beszel) · `// DOCKER` (containers on the metrics host) · `// POWER` (iRMC +
gamesbox) · `// SMB` (accounts + shares) · rail: `// ACTIVITY`, `// DISKS`,
`// IMAGE` (SD-card download), `// ACTIONS`, `// ACCESS` (web SSH terminal).

**Read-only network calls never block a request.** Proxmox (`pve_loop`, 15 s),
physical disks (`disks/list` runs smartctl per drive, 2-min cache) and Beszel
metrics (`:8097`, 20 s) all run on their own thread and are served from cache with
an `age`; stale data is labelled, never presented as live. That is why the board
kept answering on the night pve-main froze — and why the earlier version did not.

**Every write goes through a fixed-argument wrapper** on a sudoers allowlist —
`lab-apply`, `lab-drift`, `lab-samba` — invoked with argv only, never a shell
string, and each call appends to the audit log the `// ACTIONS` rail shows.

**Assets are versioned** (`?v=N`) because a cached `app.js` against new HTML looks
exactly like a broken server.
