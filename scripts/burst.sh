#!/usr/bin/env bash
# Azure burst nodes for the k3s cluster (task 2.2), from the Mac, with OpenTofu
# (deploy/tofu/azure-burst). Each node joins the tailnet and the cluster by itself at first boot.
#
#   scripts/burst.sh up [N]     create N nodes (default 1) and wait until k3s reports them Ready
#   scripts/burst.sh verify     run a test pod on a burst node, then delete it
#   scripts/burst.sh status     what Tofu holds and what the cluster sees
#   scripts/burst.sh down       drain and remove the nodes from k3s, then tofu destroy
#
# Before `up` (each time; the key is spent and deleted): Tailscale admin console, Settings > Keys >
# Generate auth key: Reusable OFF, Expiration 1 day, Ephemeral ON, Pre-approved ON, tags tag:site
# and tag:region-ap-indiasouthcentral. Save it to ~/.fedfleet-ts-burst-key, chmod 600.
# Also: `az login`, and deploy/tofu/azure-burst/burst.auto.tfvars (from the .example).
# The k3s join token is a bootstrap token made on the aggregator for this call (30 minutes); it
# goes from ssh straight into Tofu's environment and is never printed (decision 0003).
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
CMD="${1:-}"; shift || true
AGG="${AGG:-100.69.230.89}"
DIR="deploy/tofu/azure-burst"
KEY_FILE="$HOME/.fedfleet-ts-burst-key"
K="sudo k3s kubectl"
die() { echo "!! $*"; exit 1; }
now() { date -u +%s; }
agg() { ssh -o ConnectTimeout=15 "ubuntu@$AGG" "$@"; }
tofu_() { (cd "$DIR" && tofu "$@"); }

burst_nodes() { agg "$K get nodes -l fedfleet.io/role=burst -o jsonpath='{range .items[*]}{.metadata.name}{\"\\n\"}{end}'"; }

case "$CMD" in
up)
  n="${1:-1}"; [[ "$n" =~ ^[12]$ ]] || die "N must be 1 or 2"
  command -v tofu >/dev/null || die "tofu not found"
  [ -f "$DIR/burst.auto.tfvars" ] || die "$DIR/burst.auto.tfvars missing (copy the .example)"
  [ -s "$KEY_FILE" ] || die "$KEY_FILE missing (see the top of this script)"
  [ "$(stat -f %Lp "$KEY_FILE" 2>/dev/null || stat -c %a "$KEY_FILE")" = 600 ] || die "chmod 600 $KEY_FILE"
  az account show --output none 2>/dev/null || die "az login first"
  agg true || die "cannot reach the aggregator over SSH"
  t0=$(now)
  [ -d "$DIR/.terraform" ] || tofu_ init -input=false >/dev/null || die "tofu init failed"
  TF_VAR_k3s_join_token=$(agg 'sudo k3s token create --ttl 30m --description fedfleet-burst-join') \
    || die "could not create a bootstrap token"
  [ -n "$TF_VAR_k3s_join_token" ] || die "empty bootstrap token"
  TF_VAR_ts_auth_key=$(cat "$KEY_FILE"); export TF_VAR_k3s_join_token TF_VAR_ts_auth_key
  # Plan, confirm, then apply without a second prompt, so the timeline measures Azure and the
  # first boot, not how long the operator took to answer (the first run's destroy counted 28 min
  # of waiting at the prompt).
  tofu_ plan -input=false -var "nodes=$n" || die "tofu plan failed"
  read -r -p "apply this plan (type yes)? " ans; [ "$ans" = yes ] || die "not applied"
  t0=$(now)
  tofu_ apply -input=false -auto-approve -var "nodes=$n"; rc=$?
  unset TF_VAR_k3s_join_token TF_VAR_ts_auth_key
  [ "$rc" = 0 ] || die "tofu apply failed (rc $rc); scripts/burst.sh down removes what was made"
  rm -f "$KEY_FILE"; echo "   Tailscale key file deleted (one-off, now spent)"
  t1=$(now)
  echo "== waiting for $n burst node(s) Ready in k3s (up to 10 min)"
  for _ in $(seq 1 120); do
    ready=$(agg "$K get nodes -l fedfleet.io/role=burst --no-headers 2>/dev/null | awk '\$2==\"Ready\"' | wc -l" | tr -d ' ')
    [ "${ready:-0}" -ge "$n" ] && break
    sleep 5
  done
  t2=$(now)
  agg "$K get nodes -o wide -L fedfleet.io/role,fedfleet.io/cloud,fedfleet.io/residency"
  [ "${ready:-0}" -ge "$n" ] || die "only ${ready:-0} of $n Ready after 10 min (first-boot log: /var/log/fedfleet-burst.log on the node)"
  echo "== timeline (from confirming): apply $((t1 - t0)) s, apply-to-Ready $((t2 - t1)) s, total $((t2 - t0)) s"
  ;;
verify)
  node=$(burst_nodes | head -n1); [ -n "$node" ] || die "no burst node in the cluster"
  t0=$(now)
  # Pod Security in fedfleet is restricted, so the test pod is too.
  agg "$K -n fedfleet apply -f -" <<EOF || die "test pod refused"
apiVersion: v1
kind: Pod
metadata: {name: burst-check, labels: {app.kubernetes.io/part-of: fedfleet}}
spec:
  nodeSelector: {fedfleet.io/role: burst}
  automountServiceAccountToken: false
  securityContext: {runAsNonRoot: true, runAsUser: 65535, seccompProfile: {type: RuntimeDefault}}
  containers:
    - name: pause
      image: registry.k8s.io/pause:3.10.2
      resources: {requests: {cpu: 10m, memory: 16Mi}, limits: {cpu: 100m, memory: 64Mi}}
      securityContext: {allowPrivilegeEscalation: false, capabilities: {drop: [ALL]}}
EOF
  agg "$K -n fedfleet wait --for=condition=Ready pod/burst-check --timeout=180s" || { agg "$K -n fedfleet describe pod burst-check | tail -15"; die "test pod not Ready"; }
  t1=$(now)
  agg "$K -n fedfleet get pod burst-check -o wide"
  agg "$K -n fedfleet delete pod burst-check --wait=true" >/dev/null
  echo "== test pod Ready on a burst node in $((t1 - t0)) s, then deleted"
  ;;
status)
  tofu_ output 2>/dev/null || echo "(no Tofu state)"
  agg "$K get nodes -l fedfleet.io/role=burst -o wide"
  ;;
down)
  t0=$(now)
  for node in $(burst_nodes); do
    echo "== draining and removing $node from k3s"
    agg "$K drain $node --ignore-daemonsets --delete-emptydir-data --timeout=120s" >/dev/null || echo "   drain incomplete; removing anyway"
    agg "$K delete node $node" || true
  done
  t1=$(now)
  # The two secrets are only needed to create nodes; destroy takes placeholders.
  export TF_VAR_k3s_join_token=unused TF_VAR_ts_auth_key=unused
  tofu_ plan -destroy -input=false || die "tofu plan -destroy failed"
  read -r -p "destroy all of the above (type yes)? " ans; [ "$ans" = yes ] || die "not destroyed (the nodes are already out of k3s)"
  t2=$(now)
  tofu_ destroy -input=false -auto-approve || die "tofu destroy failed"
  t3=$(now)
  echo "== timeline: remove from k3s $((t1 - t0)) s, destroy $((t3 - t2)) s (from confirming)"
  az group exists -n fedfleet-burst-rg 2>/dev/null | grep -q false && echo "   fedfleet-burst-rg is gone"
  echo "   the ephemeral Tailscale node(s) drop out of the tailnet on their own a few minutes after going offline"
  ;;
*)
  sed -n '2,15p' "$0"; exit 1 ;;
esac
