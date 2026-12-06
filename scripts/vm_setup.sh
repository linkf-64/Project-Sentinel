#!/usr/bin/env bash
# Connect Sentinel to YOUR OWN Kali VM (README "Optional: use a Kali VM", steps 9-10).
# It asks for your VM name and VM login user, makes an SSH key if you have none, copies the key
# into the VM, and writes the settings to config.local.yaml. config.local.yaml is git-ignored,
# so your VM details stay on your computer.
#   scripts/vm_setup.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY=("$ROOT/.venv/bin/python"); [ -x "${PY[0]}" ] || PY=(uv run --frozen -q python)

. "$ROOT/scripts/vm_settings.sh"      # current values (defaults or your config.local.yaml)

read -r -p "libvirt VM name [$VM]: " a; VM="${a:-$VM}"
cur_user="$USER_NAME"
read -r -p "Login user in the VM [$cur_user]: " a; USER_NAME="${a:-$cur_user}"
[[ "$USER_NAME" =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo "not a valid Linux user name: $USER_NAME" >&2; exit 1; }

virsh -c "$URI" dominfo "$VM" >/dev/null 2>&1 \
    || { echo "no VM named '$VM' at $URI (see: virsh -c $URI list --all)" >&2; exit 1; }
[ "$(virsh -c "$URI" domstate "$VM" 2>/dev/null)" = "running" ] \
    || { echo "start the VM first: virsh -c $URI start $VM" >&2; exit 1; }
ip=$(virsh -c "$URI" domifaddr "$VM" --source lease 2>/dev/null \
     | awk '/ipv4/ {split($4, a, "/"); print a[1]}' | grep -v '^172\.30\.' | head -1 || true)
[ -n "${ip:-}" ] || { echo "VM $VM has no NAT address yet. Wait for it to boot, then try again." >&2; exit 1; }

if [ ! -f "$KEY" ]; then
    echo "making SSH key $KEY"
    ssh-keygen -q -t ed25519 -N "" -C "sentinel" -f "$KEY"
fi
echo "copying $KEY.pub to $USER_NAME@$ip (type the VM user's password if asked)"
ssh-copy-id -i "$KEY.pub" -o UserKnownHostsFile="$KNOWN" -o StrictHostKeyChecking=accept-new "$USER_NAME@$ip"
ssh -i "$KEY" -o UserKnownHostsFile="$KNOWN" -o BatchMode=yes -o IdentitiesOnly=yes "$USER_NAME@$ip" true \
    || { echo "key login to $USER_NAME@$ip failed" >&2; exit 1; }

SENTINEL_SET_VM="$VM" SENTINEL_SET_USER="$USER_NAME" "${PY[@]}" - <<'EOF'
import os, yaml
from pathlib import Path
p = Path("config.local.yaml")
cfg = (yaml.safe_load(p.read_text()) if p.exists() else None) or {}
kali = cfg.setdefault("tools", {}).setdefault("kali", {})
kali["backend"] = "vm"
vm = kali.setdefault("vm", {})
vm["name"] = os.environ["SENTINEL_SET_VM"]
vm["user"] = os.environ["SENTINEL_SET_USER"]
p.write_text("# Your own machine settings (git-ignored). Merged over config.yaml.\n"
             + yaml.safe_dump(cfg, sort_keys=False))
os.chmod(p, 0o600)
print(f"wrote {p}: backend vm, VM {vm['name']}, user {vm['user']}")
EOF
echo "done. Start Sentinel and switch to Kali mode."
