# Dead-man's switch (router)

The dashboard's alerts run **on the Pi** — they cannot report that the Pi itself
died. This puts the watchdog somewhere else: the router, which is always on and
sits in a different failure domain.

## Install

```sh
# 1. copy the script to the router (GL.iNet: SSH is on under System -> Advanced)
scp deadman.sh root@192.168.1.1:/root/deadman.sh
ssh root@192.168.1.1 'sed -i "s/PASTE_TOPIC_HERE/YOUR_TOPIC/" /root/deadman.sh && chmod +x /root/deadman.sh'
```

`YOUR_TOPIC`: read it on the Pi with `sudo grep NTFY_TOPIC /etc/homelab-alerts.env`
— it is the same topic your service alerts use.

```sh
# 2. schedule it (LuCI: System -> Scheduled Tasks, or /etc/crontabs/root)
*/5 * * * * /root/deadman.sh
```

## Test it

```sh
ssh root@192.168.1.1 '/root/deadman.sh'        # healthy now -> silence
ssh root@192.168.1.1 'TARGET=1 /root/deadman.sh'  # not used; instead:
```

The honest test is to point it at a dead host for one run:

```sh
ssh root@192.168.1.1 'sed -i "s#http://192.168.1.50:8090/health#http://192.168.1.50:9/health#" /root/deadman.sh
/root/deadman.sh' && sleep 2 && ssh root@192.168.1.1 '/root/deadman.sh; sed -i "s#http://192.168.1.50:9/health#http://192.168.1.50:8090/health#" /root/deadman.sh'
```

First run pushes "pi-monitor DOWN", second pushes "back" — exactly the pair you'd
get from a real outage.

## What it does not cover

Whole-house power loss (router dies too). For that you need an outside heartbeat
— a ping to healthchecks.io from the Pi — which is deliberately not set up yet.

## Gotchas (learned the hard way)

* **`scp` fails with `ash: /usr/libexec/sftp-server: not found`.** The router runs
  Dropbear + BusyBox: there is no SFTP server, and modern OpenSSH `scp` speaks
  SFTP by default. Either force the legacy protocol or just pipe the file:

  ```sh
  scp -O deadman.sh root@192.168.1.1:/root/            # legacy scp
  cat deadman.sh | ssh root@192.168.1.1 'cat > /root/deadman.sh'   # or this
  ```

* **Cron on OpenWrt is BusyBox cron**, driven by `/etc/crontabs/root`. Appending a
  line and restarting the service is more reliable than any GUI:

  ```sh
  ssh root@192.168.1.1 '(crontab -l 2>/dev/null | grep -v deadman; echo "*/5 * * * * /root/deadman.sh") | crontab -'
  ssh root@192.168.1.1 '/etc/init.d/cron restart'
  ```
