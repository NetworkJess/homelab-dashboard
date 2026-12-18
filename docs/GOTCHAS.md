# Gotchas

Every one of these cost real hours in this build. Most look like "the software is
broken" and are not. Read before deploying.

## systemd

**`NoNewPrivileges=yes` blocks `sudo` outright.** The service dies with
`sudo: The "no new privileges" flag is set, which prevents sudo from running as plain
root`. If a unit needs to escalate, that flag must be off. Keep the hardening that
still applies (`User=`, `PrivateTmp=`) and rely on a tight sudoers allowlist instead.

**A service running as an unprivileged user cannot read a `600 root` env file.**
The Proxmox token "wasn't there" for a day because `/etc/homelab-dashboard.env` was
root-only. Fix: let *systemd* read it (`EnvironmentFile=-/etc/…`) rather than the
process.

**`${VAR}` in `ExecStart` is expanded by systemd, not by the shell.** Getting this
wrong yields `Error: No command given.` from a binary that looks fine.

## The Pi specifically

**Pi OS *masks* `fake-hwclock`.** On a board with no RTC the clock then jumps on
every power cut until NTP corrects it — timestamps lie for minutes. Ship your own
restore/save pair (`pitime-restore.service` / `pitime-save.timer`).

**BusyBox `crontab` does not read stdin.** `… | crontab -` silently does nothing.
Write `/etc/crontabs/root` directly, then `/etc/init.d/cron restart`. And a final
line without a trailing newline is ignored.

**No SFTP on Dropbear.** `scp` fails with
`ash: /usr/libexec/sftp-server: not found`. Use `scp -O` or
`cat file | ssh host 'cat > /remote/path'`.

## Imaging

**A container usually has no loop devices**, so image-shrinking tools fail with
`losetup: cannot find an unused loop device`. Run them on a real host.

**`gzip` and the SSH cipher, not the card, are the bottleneck.** A Pi card reads at
~20 MB/s, but `gzip -1` on a small box tops out lower and AES over ssh on an ARM
SoC is slow. `zstd` + `-c chacha20-poly1305@openssh.com -o Compression=no` took the
same job from 3 MB/s to ~18 MB/s.

**`head -c 1M` from a decompressor kills it with SIGPIPE**, which under
`set -o pipefail` aborts the script *after* the important work — and skips the
checksum. Wrap that one pipeline in `set +o pipefail`.

**ext4's 5 % root reserve shows up as "used" over SMB.** `df` says 280 MB used,
a CIFS client says 12 GB, because SMB reports what a *non-root* user can use. Same
files. `tune2fs -m 1` reclaims it if you want it.

## Dashboard / web

**A hung host freezes a naive monitor.** Three 4-second API calls inside the
request path meant the page sat on "connecting…" exactly when the lab was down.
Poll remote things on their own thread, serve from cache, and label stale data.

**A 401 is not "API not answering".** If the session expired it should redirect to
login; a generic error message sends you debugging the wrong layer.

**Sessions in memory log you out on every restart.** Persist them (hash → expiry).

**An installed PWA and a browser tab do not share `localStorage`.** Paste a token in
one and the other has nothing. Use a cookie (per-origin) as well, and keep it off
the write endpoints so cross-site forms can't trigger actions.

**Chrome refuses to install an app whose manifest offers only SVG icons.** Ship
192/512 **PNG**; and version the filenames (`…-v2.png`) or a WebAPK never refreshes.

**`?v=N` on CSS/JS.** Cached `app.js` + new HTML looks exactly like a broken server.

## The web terminal (gotty)

**Read-only by default.** You connect, see the shell, and every keystroke is
dropped: `--permit-write` is required.

**One process only.** A stray instance from a manual test holds the port, the unit
crash-loops, and the browser talks to the stray — with a different credential, so
the right password fails. `pgrep -c -f gotty` must be 1.

**It wants a plaintext credential** (bcrypt hash → 401), and `--permit-arguments`
means the URL must carry `?arg=user@host`, or the wrapper exits immediately.

## Samba

**`include` does not expand wildcards** in at least Samba 4.19
(`include = /etc/samba/shares.d/*.conf` loads nothing, `smbclient -L` shows only
`IPC$`). Render one file and include that.

**A splitter card needs bifurcation; a switch card does not.** Wrong slot = no
disks at all, or only the first one. Check `lspci` before blaming the drives.

## SQLite

**Reusing one cursor for an outer loop and inner queries returns only the first
row.** The metrics panel showed 1 of 3 hosts until `fetchall()`.

## Alerts

**A monitor that pages on "all good" gets ignored.** Push state changes only — one
per outage, one per recovery — and keep a flag file so the second run stays quiet.

**The monitor cannot report its own death.** Something else (a router, an external
heartbeat) has to expect a signal and shout when it stops.
