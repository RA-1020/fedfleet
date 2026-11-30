#!/usr/bin/env bash
# Write (or renew) a team member's namespace-scoped kubeconfig on the aggregator.
# Run as ubuntu on the aggregator, after deploy/k8s/access-member.yaml is applied:
#   deploy/k8s/access-kubeconfig.sh [user] [hours]      (defaults: hashim, 720 = 30 days)
# The token goes straight from k3s into /home/<user>/.kube/config (mode 600, owned by the user);
# it is never printed. The member uses kubectl and helm on the aggregator over SSH, against
# https://127.0.0.1:6443, so no tailnet port beyond SSH is needed.
# Revoke early: sudo k3s kubectl -n fedfleet delete serviceaccount <user> (re-apply the YAML to
# restore it; old tokens stay invalid).
set -euo pipefail
USER_NAME="${1:-hashim}"; HOURS="${2:-720}"
[[ "$USER_NAME" =~ ^[a-z][a-z0-9-]{0,31}$ ]] || { echo "bad user name: $USER_NAME"; exit 1; }
[[ "$HOURS" =~ ^[0-9]+$ ]] && [ "$HOURS" -ge 1 ] && [ "$HOURS" -le 2160 ] || { echo "hours: 1-2160"; exit 1; }
id "$USER_NAME" >/dev/null 2>&1 || { echo "no local user $USER_NAME"; exit 1; }
TOKEN=$(sudo k3s kubectl create token "$USER_NAME" -n fedfleet --duration="${HOURS}h")
CA=$(sudo base64 -w0 /var/lib/rancher/k3s/server/tls/server-ca.crt)
sudo install -d -o "$USER_NAME" -g "$USER_NAME" -m 700 "/home/$USER_NAME/.kube"
sudo install -o "$USER_NAME" -g "$USER_NAME" -m 600 /dev/stdin "/home/$USER_NAME/.kube/config" <<CFG
apiVersion: v1
kind: Config
clusters:
- name: fedfleet
  cluster: {server: "https://127.0.0.1:6443", certificate-authority-data: "$CA"}
users:
- name: $USER_NAME
  user: {token: "$TOKEN"}
contexts:
- name: fedfleet
  context: {cluster: fedfleet, user: $USER_NAME, namespace: fedfleet}
current-context: fedfleet
CFG
grep -q "KUBECONFIG=" "/home/$USER_NAME/.bashrc" 2>/dev/null \
  || echo 'export KUBECONFIG=$HOME/.kube/config' | sudo -u "$USER_NAME" tee -a "/home/$USER_NAME/.bashrc" >/dev/null
echo "kubeconfig for $USER_NAME written; token expires $(date -u -d "+${HOURS} hours" +%FT%H:%MZ)"
