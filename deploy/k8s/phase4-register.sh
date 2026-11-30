#!/usr/bin/env bash
# Phase 4: register the three sites' PUBLIC keys with the cluster's SuperLink (it has its own
# database, so it does not know the live SuperLink's sites), and put the ServerApp's files
# (backbone, public test set, rate card) on its run volume. Run from the Mac in ~/fedfleet after
# `helm upgrade --install` has the SuperLink pod Ready.
#   deploy/k8s/phase4-register.sh
# Public keys only: site 0 and 1 from this Mac (keys/site-<i>.pub), site 2 from the Azure VM.
# Registration runs inside the SuperLink pod against 127.0.0.1:8000 (in the certificate), so the
# NetworkPolicy, which admits only labelled pods to 8000, does not need a hole for it.
set -euo pipefail
cd "$(dirname "$0")/../.."
AGG="${AGG:-fedfleet-agg}"; SITE2="${SITE2:-fedfleet-site2}"
# shellcheck disable=SC2029  # $1 (site-0/1/2) is meant to expand here, the \$d ones on the pod
reg() {   # reg <name>; the public key arrives on stdin
  ssh "ubuntu@$AGG" "sudo k3s kubectl -n fedfleet exec -i deploy/fedfleet-superlink -- sh -c '
    set -e; d=/tmp/reg; mkdir -p \$d; cat > \$d/$1.pub
    printf \"[superlink.local]\\naddress = \\\"127.0.0.1:8000\\\"\\nroot-certificates = \\\"/tls/ca.pem\\\"\\n\" > \$d/config.toml
    FLWR_HOME=\$d flwr supernode register \$d/$1.pub local --name $1 2>&1 | tail -2'"
}
for i in 0 1; do
  [ -f "keys/site-$i.pub" ] || { echo "keys/site-$i.pub missing here"; exit 1; }
  echo "== site-$i"; reg "site-$i" < "keys/site-$i.pub"
done
echo "== site-2 (public key from the Azure VM)"
ssh "ubuntu@$SITE2" 'cat ~/fedfleet/keys/site-2.pub' | reg site-2

echo "== registered on the cluster's SuperLink"
ssh "ubuntu@$AGG" "sudo k3s kubectl -n fedfleet exec deploy/fedfleet-superlink -- sh -c 'FLWR_HOME=/tmp/reg flwr supernode ls local 2>&1 | tail -12'"

echo "== the ServerApp's files on the run volume (backbone, public test set, rate card)"
ssh "ubuntu@$AGG" 'set -e
  pv=$(sudo k3s kubectl -n fedfleet get pvc fedfleet-superlink-runs -o jsonpath="{.spec.volumeName}")
  dir=/var/lib/rancher/k3s/storage/${pv}_fedfleet_fedfleet-superlink-runs
  sudo test -d "$dir" || { echo "run volume folder $dir not found"; exit 1; }
  sudo install -d -o 10001 -g 10001 "$dir/fedfleet" "$dir/fedfleet/data" "$dir/fedfleet/deploy"
  sudo install -o 10001 -g 10001 -m 640 ~/fedfleet/backbone.pt "$dir/fedfleet/backbone.pt"
  sudo install -o 10001 -g 10001 -m 640 ~/fedfleet/data/radioml_public_test.pt "$dir/fedfleet/data/radioml_public_test.pt"
  sudo install -o 10001 -g 10001 -m 640 ~/fedfleet/deploy/rates.toml "$dir/fedfleet/deploy/rates.toml"
  sudo ls -lR "$dir/fedfleet" | grep -E "backbone|radioml|rates"'
