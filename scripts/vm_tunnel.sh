#!/usr/bin/env bash
# SSH tunnel: laptop -> Kali VM. Inside the VM, 127.0.0.1:11434 (Ollama) and 127.0.0.1:8888 (SearXNG)
# reach the laptop's services. Nothing is opened on the network: the ports exist only on the VM's loopback.
# Run by the systemd user service sentinel-vm-tunnel.service (scripts/install_vm_tunnel.sh).
set -euo pipefail
# VM name, user and SSH key come from tools.kali.vm (config.yaml + your config.local.yaml)
. "$(dirname "$0")/vm_settings.sh"

ip="$(vm_nat_ip)"
[ -n "$ip" ] || { echo "VM $VM has no NAT address (is it running?)" >&2; exit 1; }

exec ssh -N -T -i "$KEY" -o UserKnownHostsFile="$KNOWN" -o BatchMode=yes -o IdentitiesOnly=yes \
    -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
    -R 127.0.0.1:11434:127.0.0.1:11434 \
    -R 127.0.0.1:8888:127.0.0.1:8888 \
    "$USER_NAME@$ip"
