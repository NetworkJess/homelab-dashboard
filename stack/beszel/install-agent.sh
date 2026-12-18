#!/usr/bin/env bash
# install-agent.sh — put the Beszel agent on a host (binary, not docker).
#   sudo bash install-agent.sh <token> [key]
set -euo pipefail
TOKEN="${1:?usage: install-agent.sh <token> [key]}"
KEY="${2:?usage: install-agent.sh <token> <hub-public-key>}"
case "$(uname -m)" in aarch64|arm64) ARCH=arm64 ;; x86_64) ARCH=amd64 ;; *) echo "unsupported arch"; exit 1 ;; esac
# fetch to a file first: piping curl into `grep -m1` closes the pipe early and
# curl reports "Failure writing output" (exit 23), which aborts under pipefail
curl -fsSL -o /tmp/beszel-release.json https://api.github.com/repos/henrygd/beszel/releases/latest
VER=$(grep -m1 '"tag_name"' /tmp/beszel-release.json | cut -d '"' -f4)
rm -f /tmp/beszel-release.json
curl -fsSL -o /tmp/beszel-agent.tgz "https://github.com/henrygd/beszel/releases/download/${VER}/beszel-agent_linux_${ARCH}.tar.gz"
mkdir -p /opt/beszel && tar -xzf /tmp/beszel-agent.tgz -C /opt/beszel && chmod +x /opt/beszel/beszel-agent
umask 077
printf 'KEY=%s\nTOKEN=%s\nHUB_URL=http://192.168.1.122:8095\nLISTEN=45876\n' "$KEY" "$TOKEN" > /etc/beszel-agent.env
umask 022
install -m 644 "$(dirname "$0")/beszel-agent.service" /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now beszel-agent
sleep 2
systemctl is-active beszel-agent && ss -ltn | grep -c 45876
