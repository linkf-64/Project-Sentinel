#!/usr/bin/env bash
# Copy the Sentinel code from this laptop to the Kali VM (~/Sentinel) and update its Python packages.
# VM-only files stay: config.local.yaml, data/history*, data/gui_state.json (pins, tool switches), data/index,
# logs, .venv.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# VM name, user and SSH key come from tools.kali.vm (config.yaml + your config.local.yaml)
. "$ROOT/scripts/vm_settings.sh"
ip=$(virsh -c "$URI" domifaddr "$VM" --source lease 2>/dev/null \
     | awk '/ipv4/ {split($4, a, "/"); print a[1]}' | grep -v '^172\.30\.' | head -1 || true)
[ -n "${ip:-}" ] || { echo "VM $VM has no NAT address (is it running?)" >&2; exit 1; }
SSH="ssh -i $KEY -o UserKnownHostsFile=$KNOWN -o BatchMode=yes -o IdentitiesOnly=yes"

rsync -a --delete -e "$SSH" \
  --exclude='.venv/' --exclude='.git/' --exclude='models/' --exclude='finetune/outputs/' \
  --exclude='__pycache__/' --exclude='.pytest_cache/' \
  --exclude='/data/history.sqlite3*' --exclude='/data/gui_state.json' --exclude='/data/index/' \
  --exclude='/data/vm/' --exclude='/logs/' \
  --exclude='docker/searxng/.env' --exclude='/config.local.yaml' --exclude='/reports/' \
  "$ROOT/" "$USER_NAME@$ip:Sentinel/"
$SSH "$USER_NAME@$ip" 'cd ~/Sentinel && ~/.local/bin/uv sync --frozen -q && echo "VM updated"'
