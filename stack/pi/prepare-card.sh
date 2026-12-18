#!/usr/bin/env bash
# prepare-card.sh — preset a freshly written Raspberry Pi OS card so it boots
# straight onto the network with SSH on. No monitor, no keyboard.
#
#   sudo ./prepare-card.sh --device /dev/sdb --hostname pi-monitor
#   sudo ./prepare-card.sh --device /dev/sdb --hostname pi-monitor --ip 192.168.1.50/24 --gw 192.168.1.1
#   ./prepare-card.sh --boot /media/admin/bootfs --root /mnt/pi-root --hostname pi-monitor
#
# Writes:
#   bootfs : `ssh` (enable SSH), `userconf.txt` (user + hashed password)
#   rootfs : /etc/hostname, /etc/hosts, optional NetworkManager static profile
# It never touches the running system and never prints the password.
set -euo pipefail

DEVICE=""; BOOT=""; ROOT=""; HOSTNAME_ARG=""; USER_ARG="pi"
IP=""; GW=""; DNS="1.1.1.1"; MOUNTED_BOOT=0; MOUNTED_ROOT=0
WORK=""

die() { echo "error: $*" >&2; exit 1; }
say() { printf '\033[1;35m==\033[0m %s\n' "$*"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --device)   DEVICE="$2"; shift 2 ;;
    --boot)     BOOT="$2"; shift 2 ;;
    --root)     ROOT="$2"; shift 2 ;;
    --hostname) HOSTNAME_ARG="$2"; shift 2 ;;
    --user)     USER_ARG="$2"; shift 2 ;;
    --ip)       IP="$2"; shift 2 ;;
    --gw)       GW="$2"; shift 2 ;;
    --dns)      DNS="$2"; shift 2 ;;
    -h|--help)  sed -n '2,20p' "$0"; exit 0 ;;
    *) die "unknown argument: $1" ;;
  esac
done
[ -n "$HOSTNAME_ARG" ] || die "--hostname is required"
[ -n "$DEVICE$BOOT" ] || die "give --device /dev/sdX (or --boot/--root mountpoints)"

cleanup() {
  [ "$MOUNTED_BOOT" = 1 ] && umount "$BOOT" 2>/dev/null || true
  [ "$MOUNTED_ROOT" = 1 ] && umount "$ROOT" 2>/dev/null || true
  [ -n "$WORK" ] && rmdir "$WORK" 2>/dev/null || true
}
trap cleanup EXIT

# ---------------------------------------------------------------- locate card
if [ -n "$DEVICE" ]; then
  [ -b "$DEVICE" ] || die "$DEVICE is not a block device"
  # /dev/sdb -> sdb1, /dev/mmcblk0 -> mmcblk0p1
  base="$(basename "$DEVICE")"
  case "$base" in
    *[0-9]) P1="${DEVICE}p1"; P2="${DEVICE}p2" ;;
    *)      P1="${DEVICE}1";  P2="${DEVICE}2"  ;;
  esac
  [ -b "$P1" ] && [ -b "$P2" ] || die "expected ${P1} (bootfs) and ${P2} (rootfs) — check lsblk"
  WORK="$(mktemp -d)"
  BOOT="$WORK/boot"; ROOT="$WORK/root"
  mkdir -p "$BOOT" "$ROOT"
  mount -o rw "$P1" "$BOOT" || die "cannot mount $P1 (is udisks holding it? unmount it first)"
  MOUNTED_BOOT=1
  mount -o rw "$P2" "$ROOT" || die "cannot mount $P2"
  MOUNTED_ROOT=1
fi

[ -d "$BOOT" ] || die "bootfs mountpoint $BOOT not found"
[ -d "$ROOT/etc" ] || die "$ROOT does not look like a rootfs (no /etc)"
[ -f "$BOOT/config.txt" ] || echo "warning: no config.txt in $BOOT — is this really bootfs?"

# --------------------------------------------------------------------- bootfs
say "bootfs: enabling SSH + creating $USER_ARG"
touch "$BOOT/ssh"

printf 'password for %s: ' "$USER_ARG"
read -rs PW; echo
[ -n "$PW" ] || die "empty password"
HASH="$(printf '%s' "$PW" | openssl passwd -6 -stdin)"
unset PW
case "$HASH" in
  '$6$'*) ;;
  *) die "openssl did not return a SHA-512 hash (got '${HASH:0:8}')" ;;
esac
printf '%s:%s\n' "$USER_ARG" "$HASH" > "$BOOT/userconf.txt"
chmod 644 "$BOOT/userconf.txt"
echo "  wrote userconf.txt ($USER_ARG)"

# --------------------------------------------------------------------- rootfs
say "rootfs: hostname -> $HOSTNAME_ARG"
printf '%s\n' "$HOSTNAME_ARG" > "$ROOT/etc/hostname"
# replace the 127.0.1.1 line, keep the rest of /etc/hosts intact
if grep -q '^127\.0\.1\.1' "$ROOT/etc/hosts"; then
  sed -i "s/^127\.0\.1\.1.*/127.0.1.1\t$HOSTNAME_ARG/" "$ROOT/etc/hosts"
else
  printf '127.0.1.1\t%s\n' "$HOSTNAME_ARG" >> "$ROOT/etc/hosts"
fi

if [ -n "$IP" ]; then
  say "rootfs: static address $IP (NetworkManager profile)"
  [ -n "$GW" ] || die "--gw is required with --ip"
  NM="$ROOT/etc/NetworkManager/system-connections/eth0-static.nmconnection"
  mkdir -p "$(dirname "$NM")"
  cat > "$NM" <<EOF
[connection]
id=eth0-static
type=ethernet
interface-name=eth0
autoconnect=true
autoconnect-priority=100

[ipv4]
method=manual
address1=$IP,$GW
dns=$DNS;
may-fail=false
EOF
  chmod 600 "$NM"
  echo "  wrote $(basename "$NM")"
else
  say "network: leaving DHCP in place (use a router reservation for a fixed lease)"
fi

# ------------------------------------------------------------------------ end
sync
say "done — eject the card and boot it"
cat <<EOF

  ssh $USER_ARG@${HOSTNAME_ARG}.local        (or the IP your router hands out)
  sudo hostnamectl set-hostname $HOSTNAME_ARG   # already done, harmless to repeat

EOF
