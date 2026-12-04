#!/usr/bin/env bash
# Block the practice lab from reaching services on this host.
#
# The lab network (br-sentinel, 172.30.0.0/24) is `internal: true`, so Docker gives it no route to the
# internet or the LAN. It can still reach the host itself at the bridge gateway 172.30.0.1, so a
# compromised lab box (or an exploit you run there) can hit any host service that listens on 0.0.0.0.
# This adds an nftables table that drops new connections from br-sentinel to the host. Replies to
# connections that the host opens (for example SSH from Sentinel to the Kali VM's lab NIC) still work.
# Traffic between lab machines is not touched (that is forwarding/bridging, not host input).
#
# Usage:
#   sudo scripts/lab_firewall.sh up        # add the rule now (lost at reboot)
#   sudo scripts/lab_firewall.sh down      # remove it
#   sudo scripts/lab_firewall.sh status    # show it
#   sudo scripts/lab_firewall.sh install   # systemd unit: add the rule at every boot (and now)
#   sudo scripts/lab_firewall.sh uninstall
set -euo pipefail

TABLE="sentinel_lab"
IFACE="br-sentinel"
UNIT="/etc/systemd/system/sentinel-lab-firewall.service"
SELF="$(readlink -f "$0")"
BIN="/usr/local/sbin/sentinel-lab-firewall"   # root-owned copy that the unit runs (not the user-writable project file)

need_root() { [[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }; }

up() {
  nft delete table inet "$TABLE" 2>/dev/null || true
  nft -f - <<EOF
table inet $TABLE {
  chain input {
    type filter hook input priority filter - 10; policy accept;
    iifname "$IFACE" ct state established,related accept
    iifname "$IFACE" counter drop comment "Sentinel lab may not open connections to the host"
  }
}
EOF
  echo "lab -> host blocked on $IFACE"
}

down() { nft delete table inet "$TABLE" 2>/dev/null && echo "removed" || echo "not present"; }

case "${1:-}" in
  up) need_root; up ;;
  down) need_root; down ;;
  status) nft list table inet "$TABLE" 2>/dev/null || echo "not present" ;;
  install)
    need_root
    install -o root -g root -m 0755 "$SELF" "$BIN"
    cat >"$UNIT" <<EOF
[Unit]
Description=Sentinel: block the practice lab from reaching host services
After=network-pre.target
Before=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$BIN up
ExecStop=$BIN down

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
    systemctl enable --now sentinel-lab-firewall.service
    echo "installed $UNIT" ;;
  uninstall)
    need_root
    systemctl disable --now sentinel-lab-firewall.service 2>/dev/null || true
    rm -f "$UNIT" "$BIN"; systemctl daemon-reload; echo "uninstalled" ;;
  *) sed -n '2,17p' "$SELF"; exit 2 ;;
esac
