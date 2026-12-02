#!/usr/bin/env bash
# Cluster teardown (WBS 13.7): remove FedFleet's Kubernetes objects from the k3s cluster, keeping a
# copy of the cluster's run folders first. Complements scripts/teardown.sh, which exports a run's
# model and stops the test federation. Prints what it finds, and with --yes removes it, timing
# each step.
#
#   scripts/teardown_cluster.sh                 plan: list what would be removed, change nothing
#   scripts/teardown_cluster.sh --yes           remove the FedFleet application objects
#   scripts/teardown_cluster.sh --yes --all     also Chaos Mesh, Hashim's access and the namespace
#
# Application objects (default): the Helm release (SuperLink, site Deployments, Services,
# NetworkPolicy, and its two volumes, whose data local-path then deletes), site 2's data claim,
# volume and StorageClass (the files in /srv/fedfleet-site2 on the Azure VM stay: Retain), any
# PodChaos objects, and the residency admission policy with the namespace label it keys on.
# Before that, the run folders on the SuperLink's runs volume are archived to
# ~/fedfleet-runs-k8s-archive/<date>.tar.gz on the aggregator, which the Blob backup then copies.
# --all also removes the Chaos Mesh release and namespace, Hashim's cluster role binding and node
# reader role, and the fedfleet namespace (with his service account, secrets and role binding).
# k3s itself is never removed here; the script prints the commands for that instead.
#
# Runs on the Mac and acts on the aggregator over SSH (sudo k3s kubectl, helm with the k3s
# kubeconfig). With LOCAL=1 it uses kubectl and helm directly (CI on kind). Refuses to remove
# anything while a run Job is active.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

AGG="${AGG:-fedfleet-agg}"
NS="${NS:-fedfleet}"
RELEASE="${RELEASE:-fedfleet}"
YES=0
ALL=0
for a in "$@"; do
  case "$a" in
    --yes) YES=1 ;;
    --all) ALL=1 ;;
    *) echo "usage: scripts/teardown_cluster.sh [--yes] [--all]"; exit 2 ;;
  esac
done
for v in "$NS" "$RELEASE"; do
  [[ "$v" =~ ^[a-z0-9][a-z0-9-]{0,40}$ ]] || { echo "NS and RELEASE: lower-case letters, digits, -"; exit 2; }
done

if [ "${LOCAL:-0}" = 1 ]; then
  k() { kubectl "$@"; }
  h() { helm "$@"; }
  remote() { bash -c "$1"; }
else
  # Arguments are quoted for the remote shell, so names and selectors arrive intact.
  k() { ssh "ubuntu@$AGG" "sudo k3s kubectl $(printf '%q ' "$@")"; }
  h() { ssh "ubuntu@$AGG" "sudo KUBECONFIG=/etc/rancher/k3s/k3s.yaml helm $(printf '%q ' "$@")"; }
  remote() { ssh "ubuntu@$AGG" "$1"; }
fi

t_all=$(date +%s)
step() { echo; echo "== $*"; t_step=$(date +%s); }
took() { echo "   ($(( $(date +%s) - t_step )) s)"; }
show() { local out; out=$("$@" 2>/dev/null) && [ -n "$out" ] && echo "$out" | sed 's/^/   /' || echo "   (none)"; }

step "what exists (namespace $NS, release $RELEASE)"
show h list -n "$NS" --short
show k -n "$NS" get deploy,svc,netpol,pvc,jobs -o name
show k -n "$NS" get podchaos -o name          # only if Chaos Mesh is installed
show k get pv fedfleet-site2-data -o name
show k get storageclass fedfleet-local -o name
show k get validatingadmissionpolicy,validatingadmissionpolicybinding fedfleet-residency -o name
if [ "$ALL" = 1 ]; then
  show h list -n chaos-mesh --short
  show k get clusterrolebinding hashim-node-reader -o name
  show k get clusterrole fedfleet-node-reader -o name
  show k get namespace "$NS" chaos-mesh -o name
fi
took

active=$(k -n "$NS" get jobs -o jsonpath='{range .items[*]}{.metadata.name}={.status.active}{"\n"}{end}' 2>/dev/null | grep -c '=[1-9]')
if [ "${active:-0}" -gt 0 ]; then
  echo; echo "!! a run Job is active in $NS; wait for it to finish (kubectl -n $NS get jobs)"; exit 1
fi

if [ "$YES" != 1 ]; then
  echo; echo "plan only, nothing changed. Run with --yes to remove the application objects"
  [ "$ALL" = 1 ] && echo "(and --all for Chaos Mesh, Hashim's access and the namespace)."
  exit 0
fi

step "archiving the cluster's run folders"
if k -n "$NS" get deploy "$RELEASE-superlink" -o name >/dev/null 2>&1; then
  stamp=$(date -u +%Y%m%d-%H%M%S)
  if [ "${LOCAL:-0}" = 1 ]; then
    mkdir -p "${ARCHIVE_DIR:-/tmp/fedfleet-runs-k8s-archive}"
    out="${ARCHIVE_DIR:-/tmp/fedfleet-runs-k8s-archive}/$stamp.tar.gz"
    kubectl -n "$NS" exec "deploy/$RELEASE-superlink" -- tar czf - -C /home/fedfleet . > "$out" || { echo "!! archive failed"; exit 1; }
  else
    # shellcheck disable=SC2088  # ~ is for the aggregator's shell, not this one
    out="~/fedfleet-runs-k8s-archive/$stamp.tar.gz"
    remote "mkdir -p ~/fedfleet-runs-k8s-archive && sudo k3s kubectl -n $NS exec deploy/$RELEASE-superlink -- tar czf - -C /home/fedfleet . > $out && ls -l $out" \
      || { echo "!! archive failed; nothing removed"; exit 1; }
  fi
  echo "   $out"
else
  echo "   no SuperLink Deployment, nothing to archive"
fi
took

step "removing the Helm release $RELEASE (its pods, services, network policy and volumes)"
h uninstall "$RELEASE" -n "$NS" --wait --timeout 3m 2>/dev/null || echo "   (no release)"
k -n "$NS" delete pvc "$RELEASE-superlink-state" "$RELEASE-superlink-runs" --ignore-not-found --wait=true
took

step "removing site 2's data claim, volume and StorageClass (files on the VM stay)"
k -n "$NS" delete pvc site2-data --ignore-not-found --wait=true
k delete pv fedfleet-site2-data --ignore-not-found
k delete storageclass fedfleet-local --ignore-not-found
took

step "removing chaos experiments and the residency policy"
k -n "$NS" delete podchaos --all --ignore-not-found 2>/dev/null || true
k delete validatingadmissionpolicybinding fedfleet-residency --ignore-not-found
k delete validatingadmissionpolicy fedfleet-residency --ignore-not-found
k label namespace "$NS" fedfleet.io/residency-enforced- 2>/dev/null || true
took

if [ "$ALL" = 1 ]; then
  step "removing Chaos Mesh, Hashim's access and the namespace $NS"
  h uninstall chaos-mesh -n chaos-mesh --wait --timeout 3m 2>/dev/null || echo "   (no Chaos Mesh release)"
  k delete namespace chaos-mesh --ignore-not-found --wait=true
  k delete clusterrolebinding hashim-node-reader --ignore-not-found
  k delete clusterrole fedfleet-node-reader --ignore-not-found
  k delete namespace "$NS" --ignore-not-found --wait=true
  took
fi

step "what is left"
show k -n "$NS" get all,pvc -o name
show k get pv -o name
show k get validatingadmissionpolicy -o name
took

echo
echo "== cluster teardown took $(( $(date +%s) - t_all )) s"
if [ "$ALL" = 1 ] && [ "${LOCAL:-0}" != 1 ]; then
  cat <<'EOF'
k3s itself is still installed. To remove it as well (not reversible without reinstalling):
  Azure VM:   sudo /usr/local/bin/k3s-agent-uninstall.sh
  aggregator: sudo /usr/local/bin/k3s-uninstall.sh   (then remove the k3s FORWARD and 6443 INPUT rules
              from /etc/iptables/rules.v4, and re-run scripts/perimeter_check.py --update)
EOF
fi
