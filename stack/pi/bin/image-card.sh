#!/usr/bin/env bash
# image-card.sh — pull a whole-disk image of the Pi's SD card over ssh.
#
# Runs on the workbench (192.168.1.121), reads the card on the Pi with dd and
# streams it through gzip. Write-once, read-only: nothing on the Pi is modified.
#
#   ./image-card.sh                 # image pi-monitor to the share
#   ./image-card.sh --host pi@192.168.1.50 --dest /path
#
# Notes
#  * This is a "warm" image: the root filesystem is mounted and live, so the
#    capture is crash-consistent rather than bit-perfect (ext4's journal replays
#    on first boot). For a bit-perfect image, power the Pi off and image the card
#    on another machine.
#  * The image is compressed; shrink it before reflashing with pishrink.sh so it
#    fits a smaller card and grows the filesystem on first boot:
#      wget -O pishrink.sh https://raw.githubusercontent.com/Drewsif/PiShrink/master/pishrink.sh
#      sudo bash pishrink.sh pi-YYYYMMDD.img
set -euo pipefail

HOST="pi@192.168.1.50"
KEY="/root/.ssh/id_ed25519"
DEV="/dev/mmcblk0"
DEST="/projects/homelab/backups/pi-monitor/images"

while [ $# -gt 0 ]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    --key)  KEY="$2";  shift 2 ;;
    --dev)  DEV="$2";  shift 2 ;;
    --dest) DEST="$2"; shift 2 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "unknown arg: $1"; exit 1 ;;
  esac
done

mkdir -p "$DEST"
STAMP=$(date +%Y%m%d-%H%M)
# zstd when available: gzip -1 tops out around 24 MB/s on this box, which would
# throttle the whole pipeline; zstd -3 does ~200 MB/s and compresses as well.
if command -v zstd >/dev/null; then COMP="zstd -3 -T0"; EXT="img.zst"; else COMP="gzip -1"; EXT="img.gz"; fi
OUT="$DEST/pi-monitor-$STAMP.$EXT"

echo "== reading $DEV on $HOST"
SIZE=$(ssh -i "$KEY" "$HOST" "sudo blockdev --getsize64 $DEV")
echo "   card: $((SIZE / 1024 / 1024 / 1024)) GiB"

# quiesce what we can without stopping the box: flush and drop caches
ssh -i "$KEY" "$HOST" "sync; sudo sh -c 'echo 3 > /proc/sys/vm/drop_caches'" || true

echo "== streaming to $OUT"
START=$(date +%s)
# chacha20 is the fast cipher on Pi-class ARM (no AES instructions); plain SSH
# compression would fight gzip, so it is off. ~18 MB/s vs ~2.5 MB/s with defaults.
SSH_OPTS=(-c chacha20-poly1305@openssh.com -o Compression=no -i "$KEY")
ssh "${SSH_OPTS[@]}" "$HOST" "sudo dd if=$DEV bs=4M status=none" \
  | $COMP > "$OUT"

END=$(date +%s)
RAW=$SIZE
PACKED=$(stat -c %s "$OUT")
echo "== done in $((END - START))s: $(numfmt --to=iec "$PACKED") compressed from $(numfmt --to=iec "$RAW")"

echo "== verifying the archive"
case "$OUT" in
  *.zst) zstd -t "$OUT" && echo "   stream OK" ;;
  *)     gzip -t "$OUT" && echo "   stream OK" ;;
esac

echo "== partition table of the image"
# `head` closes the pipe early, which kills the decompressor with SIGPIPE — that
# must not abort the script (it did once, silently skipping the checksum).
set +o pipefail
case "$OUT" in
  *.zst) zstd -dc "$OUT" 2>/dev/null | head -c 1048576 > /tmp/imghead.bin ;;
  *)     gunzip -c "$OUT" 2>/dev/null | head -c 1048576 > /tmp/imghead.bin ;;
esac || true
set -o pipefail
# tools disagree on truncated images (parted refuses, fdisk may be absent), so
# read the MBR partition table directly — it lives in the first 512 bytes.
python3 - <<'PY'
import struct
data = open("/tmp/imghead.bin", "rb").read(512)
if data[510:512] != b"\x55\xaa":
    print("   no MBR signature — image is not a bootable disk image"); raise SystemExit
for i in range(4):
    e = data[446 + i * 16: 462 + i * 16]
    status, ptype = e[0], e[4]
    start = struct.unpack("<I", e[8:12])[0]
    count = struct.unpack("<I", e[12:16])[0]
    if ptype == 0:
        continue
    kind = {0x0c: "FAT32", 0x83: "Linux", 0x05: "extended", 0xee: "GPT-protective"}.get(ptype, f"0x{ptype:02x}")
    print(f"   part{i+1}: {kind:16} start {start*512/1e9:6.2f} GB  size {count*512/1e9:5.2f} GB")
PY
rm -f /tmp/imghead.bin

sha256sum "$OUT" | tee "$OUT.sha256"
echo "== image: $OUT"
case "$OUT" in
  *.zst) echo "   to restore: zstd -dc $OUT | sudo dd of=/dev/sdX bs=4M status=progress" ;;
  *)     echo "   to restore: gunzip -c $OUT | sudo dd of=/dev/sdX bs=4M status=progress" ;;
esac
