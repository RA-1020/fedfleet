#!/usr/bin/env bash
# Join fedfleet-site2 (Azure) as a k3s agent. Rohaan starts the VM first.
# The token is read from a root-only file, never passed on the command line or committed.
# It is a short-lived BOOTSTRAP token (agents only), never the server token (decision 0003),
# piped from the aggregator so it is never on screen (deploy/k8s/REBUILD.md, step 2):
#   ssh ubuntu@fedfleet-agg 'sudo k3s token create --ttl 20m --description site2-join' \
#     | ssh ubuntu@fedfleet-site2 'sudo sh -c "umask 077; cat > /root/k3s-token"'
# Keep the file after the join: k3s-agent waits for it at every start ("Waiting for file
# /root/k3s-token to be created"), although an expired token is enough once joined (2.8 drill).
# Usage: CONFIRM=yes deploy/k8s/join-agent.sh <server Tailscale IP>
# Undo: sudo /usr/local/bin/k3s-agent-uninstall.sh
set -euo pipefail
K3S_VERSION="v1.37.3+k3s1"   # pinned (stable on 8 Dec 2026); same as install-server.sh; re-check the channel on the day
[ "$(hostname)" = "fedfleet-site2" ] || { echo "not fedfleet-site2, stopping"; exit 1; }
[ "${CONFIRM:-}" = "yes" ] || { echo "set CONFIRM=yes after Rohaan's go"; exit 1; }
# UPGRADE=yes: the agent is already joined; reinstall it in place at K3S_VERSION with the same
# flags (deploy/k8s/UPGRADE.md). Skips the "port in use" check.
UPGRADE="${UPGRADE:-no}"
SERVER_IP="${1:?usage: join-agent.sh <server Tailscale IP>}"
sudo test -s /root/k3s-token || { echo "/root/k3s-token missing"; exit 1; }
TS_IP=$(tailscale ip -4 | head -n1)

# The live site must be healthy before and after, and nothing may hold k3s's agent ports.
site_ok() { systemctl is-active --quiet fedfleet-site; }
site_ok || { echo "fedfleet-site is not active; stopping (start it with cloud_up.sh first)"; exit 1; }
if [ "$UPGRADE" = "yes" ]; then
  command -v k3s >/dev/null || { echo "UPGRADE=yes but k3s is not installed, stopping"; exit 1; }
  echo "upgrade in place: $(k3s --version | head -n1) -> ${K3S_VERSION}"
elif sudo ss -ltnup | grep -E ':(10250|10010|10248|10249|10256|8472) '; then echo "a k3s port is in use, stopping"; exit 1; fi
echo "== FORWARD chain before (pod traffic must not hit a REJECT here)"
sudo iptables -S FORWARD

# The B2s has 2 CPUs and also trains site 2: give the agent half weight before it first starts,
# as on the server, so training always wins under contention.
sudo mkdir -p /etc/systemd/system/k3s-agent.service.d
printf '[Service]\nCPUWeight=50\n' | sudo tee /etc/systemd/system/k3s-agent.service.d/10-fedfleet.conf >/dev/null
sudo systemctl daemon-reload

curl -sfL https://get.k3s.io | INSTALL_K3S_VERSION="$K3S_VERSION" K3S_URL="https://${SERVER_IP}:6443" \
  K3S_TOKEN_FILE=/root/k3s-token sh -s - agent \
  --node-ip "$TS_IP" --flannel-iface tailscale0 \
  --node-label fedfleet.io/cloud=azure --node-label fedfleet.io/site=site2 \
  --node-label fedfleet.io/residency=apac

echo "== after join"
systemctl is-active k3s-agent
systemctl show k3s-agent -p CPUWeight
sleep 5
if ! site_ok; then echo "FAIL: fedfleet-site is not active after the join"; exit 1; fi
echo "post-join check passed: k3s-agent and fedfleet-site active"
