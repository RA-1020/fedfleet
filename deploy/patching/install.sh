#!/usr/bin/env bash
# Patch automation on a FedFleet VM (task 15.6). Idempotent; run from the repository checkout.
#   sudo deploy/patching/install.sh agg     # aggregator: both configs + the hourly status check
#   sudo deploy/patching/install.sh site    # Azure site: both configs only
#   DRY=1 deploy/patching/install.sh agg    # print what would change, change nothing
# It keeps Ubuntu's daily unattended security upgrades, forbids automatic reboots, and stops
# needrestart from restarting FedFleet's own services after a library upgrade (see README.md).
set -euo pipefail
role="${1:-}"
case "$role" in agg|site) ;; *) echo "usage: $0 agg|site" >&2; exit 2 ;; esac
here="$(cd "$(dirname "$0")" && pwd)"
DRY="${DRY:-0}"

if [ "$DRY" != 1 ] && [ "$(id -u)" != 0 ]; then echo "run with sudo (or DRY=1)" >&2; exit 1; fi
command -v unattended-upgrade >/dev/null || { echo "unattended-upgrades is not installed" >&2; exit 1; }
command -v needrestart >/dev/null || { echo "needrestart is not installed" >&2; exit 1; }

put() {  # put SRC DEST: copy if different, report either way
  if cmp -s "$1" "$2" 2>/dev/null; then echo "unchanged  $2"; return; fi
  echo "install    $2"
  [ "$DRY" = 1 ] || install -m 0644 "$1" "$2"
}

put "$here/52fedfleet-unattended" /etc/apt/apt.conf.d/52fedfleet-unattended
put "$here/needrestart-fedfleet.conf" /etc/needrestart/conf.d/fedfleet.conf

if [ "$role" = agg ]; then
  put "$here/fedfleet-patch-status.service" /etc/systemd/system/fedfleet-patch-status.service
  put "$here/fedfleet-patch-status.timer" /etc/systemd/system/fedfleet-patch-status.timer
  if [ "$DRY" != 1 ]; then
    systemctl daemon-reload
    systemctl enable --now fedfleet-patch-status.timer >/dev/null
    systemctl start fedfleet-patch-status.service
  fi
fi

if [ "$DRY" != 1 ]; then
  echo "--- check"
  systemctl is-enabled unattended-upgrades apt-daily-upgrade.timer | paste -sd' ' - | sed 's/^/unattended upgrades: /'
  apt-config dump | grep -E '^Unattended-Upgrade::Automatic-Reboot ' || true
  grep -h 'override_rc' /etc/needrestart/conf.d/fedfleet.conf
  [ "$role" = agg ] && cat /var/lib/fedfleet/patch-status.json
fi
exit 0
