# beszel — per-host metrics, and the bridge into the dashboard

Two things live here.

## 1. Agents (`install-agent.sh`)

Binary, not Docker, so it works on the Pi 3B+ and on hosts with no engine.

    sudo bash install-agent.sh <token>      # per host; KEY is shared

Installs `/opt/beszel/beszel-agent`, `/etc/beszel-agent.env` and
`beszel-agent.service`, then the agent dials the hub
(`HUB_URL=http://192.168.1.122:8095`). Each host needs **its own token** from
Beszel → *Add system*; the `KEY` is the hub's public key and is the same everywhere.
A 401 in the agent log means the token doesn't match a system in the hub.

## 2. `beszel-metrics.py` — the bridge

The hub's HTTP API needs a user token, but the hub runs **on the same CT** as this
bridge, so it reads `/opt/beszel_data/data.db` read-only instead. No credentials.

    GET /metrics   hosts[] with cpu/mem/disk/net/load/uptime,
                   updates {total, security}, services {total, failed},
                   docker {available, running, total, containers[]}
    GET /health

`systemd`: `beszel-metrics.service`, port **8097**, runs on `.122` (the Docker host).
The dashboard caches it 20 s and serves the last good payload with `age`/`stale`.

## Per-host Docker

One bridge per Docker host: each reads its own socket and reports its own
containers. A future "apps" LXC gets `install-agent.sh` + its own bridge on another
port; the dashboard merges the lists.

## Gotcha

Looping a `sqlite3` cursor while running inner queries on the **same** cursor
silently returns only the first row — that's why the panel first showed 1 of 3
hosts. `fetchall()` before the loop.
