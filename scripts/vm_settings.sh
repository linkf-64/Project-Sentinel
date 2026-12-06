# Source this file: it sets VM, URI, USER_NAME, KEY and KNOWN from tools.kali.vm in
# config.yaml + config.local.yaml (each user's own VM settings). SENTINEL_VM, SENTINEL_LIBVIRT_URI
# and SENTINEL_VM_USER override them. It also defines vm_nat_ip.
# shellcheck shell=bash
_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
_PY="$_ROOT/.venv/bin/python"
_read_vm() {
    local code='
import shlex
from core.config import load_config
from tools.kali_box import VM_DEFAULTS
v = {**VM_DEFAULTS, **(load_config().get("tools", {}).get("kali", {}).get("vm") or {})}
for k, n in (("name", "VM"), ("libvirt_uri", "URI"), ("user", "USER_NAME"), ("ssh_key", "KEY"), ("known_hosts", "KNOWN")):
    print(f"_CFG_{n}={shlex.quote(str(v[k]))}")
'
    if [ -x "$_PY" ]; then (cd "$_ROOT" && "$_PY" -c "$code")
    else (cd "$_ROOT" && uv run --frozen -q python -c "$code"); fi
}
eval "$(_read_vm)" || { echo "cannot read the VM settings from config.yaml / config.local.yaml" >&2; exit 1; }
VM="${SENTINEL_VM:-$_CFG_VM}"
URI="${SENTINEL_LIBVIRT_URI:-$_CFG_URI}"
USER_NAME="${SENTINEL_VM_USER:-$_CFG_USER_NAME}"
KEY="${_CFG_KEY/#\~/$HOME}"
KNOWN="${_CFG_KNOWN/#\~/$HOME}"
unset _CFG_VM _CFG_URI _CFG_USER_NAME _CFG_KEY _CFG_KNOWN _PY

vm_nat_ip() {  # NAT address of the VM (not the lab address 172.30.0.x); empty if there is none
    virsh -c "$URI" domifaddr "$VM" --source lease 2>/dev/null \
        | awk '/ipv4/ {split($4, a, "/"); print a[1]}' | grep -v '^172\.30\.' | head -1 || true
}
