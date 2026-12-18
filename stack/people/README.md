# people — who can log into what

Read-only account inventory for the dashboard's `// PEOPLE` panel.

`collect.py` (root, `people-collect.timer`: 4 min after boot, then every 15) pipes
`remote_probe.py` into each host **over ssh stdin** — nothing is installed on the
far end. For every login account it records uid, groups, `sudo -l -U` rights, key
count, shell and last login, then merges `accounts.yml` (what each account is *for*)
and the tailnet's own device→owner view. Output: `/var/lib/homelab-dashboard/people.json`.

    pi-monitor   root  admin · sudo ALL   Pi root — collection timers, backups
    dev-homelab  admin  sudo some       Samba share login (nologin, HOME=/workspace)

Hosts it cannot reach are reported with the real ssh error, never guessed at.

## accounts.yml

Plain `host:user: "purpose"` lines plus `defaults:`. Add a line, wait for the next
collection, it appears in the panel. **Split on the last colon** — the key itself
contains one.

## What it needs

- the Pi's key (`/opt/homelab/backup/id_ed25519`) in each host's
  `/root/.ssh/authorized_keys`; `media` and `pve-main` have it, `dev-college`
  deliberately does not.
- `tailscale status --json` for the device chips.

Read-only by construction: `getent`, `id`, `sudo -l -U`, `lastlog`, key counts,
`pdbedit -L`. No writes, no state on the remote side.
