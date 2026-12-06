#!/usr/bin/env bash
# Install and start the systemd user service for the laptop -> Kali VM tunnel (scripts/vm_tunnel.sh).
#   scripts/install_vm_tunnel.sh            install + start
#   scripts/install_vm_tunnel.sh --remove   stop + remove
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
UNIT="$HOME/.config/systemd/user/sentinel-vm-tunnel.service"

if [ "${1:-}" = "--remove" ]; then
    systemctl --user disable --now sentinel-vm-tunnel.service 2>/dev/null || true
    rm -f "$UNIT"
    systemctl --user daemon-reload
    echo "removed"
    exit 0
fi

mkdir -p "$(dirname "$UNIT")"
cat > "$UNIT" <<EOF
[Unit]
Description=Sentinel: SSH tunnel so the Kali VM can use the laptop's Ollama and SearXNG
After=network-online.target

[Service]
ExecStart="$ROOT/scripts/vm_tunnel.sh"
Restart=always
RestartSec=15

[Install]
WantedBy=default.target
EOF
chmod +x "$ROOT/scripts/vm_tunnel.sh"
systemctl --user daemon-reload
systemctl --user enable --now sentinel-vm-tunnel.service
systemctl --user --no-pager status sentinel-vm-tunnel.service | head -5
