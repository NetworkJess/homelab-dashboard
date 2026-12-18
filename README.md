# homelab

A small, self-hosted homelab setup you can actually re-build from scratch: one
dashboard that stays up when the hypervisor doesn't, plus the pieces around it that
make it a *lab* rather than a status page.

Everything is **Python standard library + systemd**. No Docker requirement for the
monitor, no Prometheus/Grafana, no exporter zoo. The one Docker host in the example
is the media CT, and even there the monitoring is optional.

```
        ┌────────────┐   watches   ┌──────────────────────────────────────┐
        │  router    │────────────▶│  pi-monitor  (always on, the "map")   │
        │ dead-man's │             │  dashboard · alerts · console · ssh   │
        └────────────┘             └───────────────┬──────────────────────┘
                                                   │ API + checks
        ┌────────────┐   power    ┌────────────────▼──────────────────────┐
        │  iRMC/BMC  │◀───────────│  hypervisor (Proxmox)                 │
        └────────────┘             │  VMs/CTs: media, apps, agent          │
                                   └───────────────────────────────────────┘
```

## What's in here

| path | what it is |
|---|---|
| `dashboard/` | the board: services, hosts, accounts, metrics, power, terminal. Three doors (admin password, tailnet, mobile token) |
| `pi/` | how the Pi is built: `provision.sh`, `prepare-card.sh`, systemd units, backup/restore/image scripts |
| `people/` | account inventory — who can log into what, with sudo rights and key counts |
| `ansible/` | desired state for those accounts; `--check` reports drift, one command applies it |
| `samba/` | create/modify SMB accounts and shares from the dashboard |
| `alerts/` | service / guest / node alerting to ntfy |
| `router/` | dead-man's switch — the router watches the Pi |
| `smart/` | disk health, on a schedule that actually fires |
| `beszel/` | per-host metrics agents + a DB→JSON bridge for the dashboard |
| `irmc/` | power on/off/cycle over IPMI (for old BMCs with no Redfish) |
| `audit/` | one JSON line per action the dashboard performs |

## Start here

**[docs/INSTALL.md](docs/INSTALL.md)** — a fresh install, in order, with the values
you need to choose and the ones you must replace.

**[docs/GOTCHAS.md](docs/GOTCHAS.md)** — every bug that cost real hours in this
build, so it doesn't cost you any. Read it *before* you deploy; half of them look
like "the software is broken" and are not.

## Design rules

- **One working, reachable thing per step.** "Live at <url>, verified" beats a plan.
- **The monitor must not live inside what it monitors.** Hence the Pi.
- **Every service earns a row in the registry.** A map that lies is worse than none.
- **A page request never waits on a network call.** Proxmox, disks and metrics are
  polled on their own threads and served from cache with an age; stale is labelled.
- **Nothing runs a shell from a web request.** Privileged actions go through
  fixed-argument wrappers on a sudoers allowlist, argv only, every call audited.
- **Alerts push state changes, not liveness.** One message per outage, one per
  recovery, or you learn to ignore them.

## Status

Built and running as a real homelab (a Fujitsu RX300 with Proxmox, a Pi 3B+ and a
spare gaming PC). The numbers in examples are `192.168.1.0/24` placeholders —
replace them with your own.

MIT licensed. Issues and "this didn't work on my hardware" reports welcome.
