# ansible — desired state for accounts

The write half of `// PEOPLE`. `users.yml` says which accounts should exist where;
`--check` says what differs; the panel's **apply drift** button makes it true.

    inventory.yml        hosts + accounts, declared PER HOST
    group_vars/all.yml   lab_keys (public keys to install), lab_passwordless_sudo
    users.yml            the play
    bin/ansible-drift.py run --check, summarise to /var/lib/homelab-dashboard/ansible.json

## Why per-host users

`admin` is a **Samba-only** account on `dev-homelab` (`$HOME=/workspace`, shell
`/usr/sbin/nologin`) but a real login with sudo on `pve-main` and `hermes-agent`.
A single shared user list silently changed the Samba account's shell the first time
this ran. Hosts are listed individually for that reason.

## Keys

`lab_keys: {}` is empty by default — an empty map means `authorized_keys` is never
touched. Add `admin: "ssh-ed25519 AAAA…"` and the key is installed on the
`lab_keyed` group only (login-capable hosts, not the Samba box).

## Passwordless sudo

Accounts created by this play have no password, and sudo wants one. So
`lab_passwordless_sudo: true` writes `/etc/sudoers.d/90-lab-admin` for the named
users on `lab_keyed` hosts, validated with `visudo -cf` before it lands. Set it
false to require passwords.

## Running it

    # read-only: what would change?
    sudo -u homelab sudo -n /usr/local/bin/lab-drift

    # make it true (this is what the dashboard button calls)
    sudo -u homelab sudo -n /usr/local/bin/lab-apply

Both are fixed-argument wrappers in `/usr/local/bin`, the only things
`/etc/sudoers.d/90-lab-apply` allows. The drift check runs hourly
(`ansible-drift.timer`) and after boot.
