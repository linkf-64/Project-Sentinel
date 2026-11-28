#!/usr/bin/env bash
# SSH tunnel: laptop -> Kali VM. Inside the VM, 127.0.0.1:11434 (Ollama) and 127.0.0.1:8888 (SearXNG)
# reach the laptop's services. Nothing is opened on the network: the ports exist only on the VM's loopback.
# Run by the systemd user service sentinel-vm-tunnel.service (scripts/install_vm_tunnel.sh).
set -euo pipefail
VM="${SENTINEL_VM:-kali-linux}"
URI="${SENTINEL_LIBVIRT_URI:-qemu:///system}"
USER_NAME="${SENTINEL_VM_USER:-linkkali}"
KEY="$HOME/.ssh/sentinel_kali"
KNOWN="$HOME/.ssh/sentinel_kali_known_hosts"

# the VM's NAT address (not the lab address 172.30.0.6)
ip=$(virsh -c "$URI" domifaddr "$VM" --source lease 2>/dev/null \
     | awk '/ipv4/ {split($4, a, "/"); print a[1]}' | grep -v '^172\.30\.' | head -1 || true)
if [ -z "${ip:-}" ]; then
    echo "VM $VM has no NAT address (is it running?)" >&2
    exit 1
fi

exec ssh -N -T -i "$KEY" -o UserKnownHostsFile="$KNOWN" -o BatchMode=yes -o IdentitiesOnly=yes \
    -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
    -R 127.0.0.1:11434:127.0.0.1:11434 \
    -R 127.0.0.1:8888:127.0.0.1:8888 \
    "$USER_NAME@$ip"
