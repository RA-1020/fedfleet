#!/usr/bin/env bash
# Install the Run Command break-glass sudoers file on the aggregator (fedfleet-vcn), as ubuntu.
#   deploy/oracle/break-glass/install.sh
# Checks the command paths it names, validates the file with visudo before installing it, and
# prints what ocarun may now run. Undo: sudo rm /etc/sudoers.d/fedfleet-ocarun
set -euo pipefail
cd "$(dirname "$0")"
[ "$(hostname)" = "fedfleet-vcn" ] || { echo "not fedfleet-vcn, stopping"; exit 1; }
id ocarun >/dev/null 2>&1 || { echo "user ocarun not found (Run Command plugin not set up?)"; exit 1; }
for c in /usr/bin/systemctl /usr/bin/tailscale; do [ -x "$c" ] || { echo "$c missing; fix the paths"; exit 1; }; done
sudo grep -qE '^[@#]includedir /etc/sudoers.d' /etc/sudoers || { echo "/etc/sudoers does not include sudoers.d"; exit 1; }
sudo visudo -cf fedfleet-ocarun
sudo install -m 0440 -o root -g root fedfleet-ocarun /etc/sudoers.d/fedfleet-ocarun
sudo visudo -c >/dev/null && echo "sudoers valid"
sudo -l -U ocarun | sed -n '/may run/,$p'
