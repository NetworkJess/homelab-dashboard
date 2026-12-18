# samba — accounts and shares, from the dashboard

`// SMB` on the command centre creates accounts, rotates passwords, enables,
disables, deletes, and creates/removes shares — all against `dev-homelab` (`.120`),
which is the only SMB box in the lab.

    samba-manage.py   runs on .120 as root; owns the model and renders the config
    lab-samba         the Pi-side wrapper (sudoers allowlist, ops enumerated twice)
    90-lab-samba      homelab ALL=(root) NOPASSWD: /usr/local/bin/lab-samba

## Model

`/etc/samba/shares.json` is the registry; `/etc/samba/shares.conf` is **rendered**
from it and `smb.conf` includes that one file. A share is never half-edited.

    {"shares": {"homelab": {"path": "/workspace", "users": ["admin"],
                            "writable": true, "force_user": "admin"}}}

## Gotcha that cost an hour

This Samba build (4.19, Ubuntu 24.04) **does not expand a wildcard in `include`** —
`include = /etc/samba/shares.d/*.conf` loaded nothing and `smbclient -L` showed only
`IPC$`. One rendered file is the fix.

## Passwords

Generated inside `samba-manage.py`, printed **once** as JSON and never stored. The
UI shows it in the panel header; lose it and rotate.

## Protections

`admin` cannot be deleted from the panel ("your main account"), and `homelab`
cannot be removed from it. Both are the lab's own access — the panel refuses rather
than trusting a confirm dialog.
