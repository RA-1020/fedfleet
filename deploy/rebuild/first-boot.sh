#!/bin/bash
# First-boot script for the rebuild drill's VM (task 2.9). scripts/rebuild_drill.sh fills in the
# two placeholders and passes the result to Azure as custom data; it runs once, as root.
#   __TS_AUTHKEY__  one-off, ephemeral, pre-approved Tailscale key tagged tag:aggregator and
#                   tag:region-ap-indiasouthcentral. Azure keeps custom data with the VM, so the key
#                   must be one-off: it is spent here, and a copy read later cannot join anything.
#   __TS_HOSTNAME__ the machine's tailnet name (fedfleet-rebuild)
# It only joins the tailnet. Everything else is done by deploy/rebuild/install.sh over Tailscale
# SSH, exactly as after a real loss, so the drill measures the documented procedure.
set -euxo pipefail
exec > >(tee -a /var/log/fedfleet-rebuild.log) 2>&1
mkdir -p /var/lib/fedfleet-rebuild
date +%s.%N > /var/lib/fedfleet-rebuild/boot_started
curl -fsSL https://tailscale.com/install.sh | sh
set +x                                   # never trace the key into the logs
umask 077
printf '%s' '__TS_AUTHKEY__' > /run/fedfleet-ts-join
tailscale up --auth-key=file:/run/fedfleet-ts-join --hostname='__TS_HOSTNAME__' --ssh
rm -f /run/fedfleet-ts-join
umask 022
set -x
date +%s.%N > /var/lib/fedfleet-rebuild/tailscale_up
