#!/usr/bin/env bash
# Integration test on Kubernetes (task 15.2): the Helm chart on a kind cluster, under Pod Security
# "restricted", then helm test and a 2-round federation through deploy/k8s/submit-job.yaml.
#   KIND_CLUSTER=chart-testing scripts/ci_kind.sh
# Assumes a kind cluster named $KIND_CLUSTER (default chart-testing) exists, kubectl points at it,
# and the image fedfleet:ci is built (docker build -f deploy/local/Dockerfile -t fedfleet:ci .).
# Uses values-ci.yaml (single node, only the residency selector) and the namespace fedfleet-ci,
# with the residency policy (deploy/k8s/policies/residency.yaml) enforced there. The run is
# judged by rounds.jsonl, not by the Job status: every round must have all 3 sites replying and
# round 2 must reach the known synthetic-data accuracy. Exit code 0 only if everything passes.
set -euo pipefail
cd "$(dirname "$0")/.."

CLUSTER="${KIND_CLUSTER:-chart-testing}"
NS=fedfleet-ci
ROUNDS=2
SITES=3
WANT_ACC=0.2485          # global_acc after round 2 on synthetic data (same as every plain run)
ACC_TOL=0.01             # same tolerance as the federation job (scripts/ci_check_runs.py)
JOB_TIMEOUT="${JOB_TIMEOUT:-1200}"   # seconds to wait for the run Job
RUN_NAME="ci-kind-$(date -u +%H%M%S)"   # new folder on every run, so a re-run never appends

dump() {
  echo "== failure: cluster state"
  kubectl get pods -A -o wide || true
  kubectl -n "$NS" describe pods || true
  for p in $(kubectl -n "$NS" get pods -o name 2>/dev/null); do
    echo "--- $p (last 50 lines)"
    kubectl -n "$NS" logs "$p" --all-containers --tail=50 || true
  done
  kubectl get events -n "$NS" --sort-by=.lastTimestamp || true
}
finish() {
  status=$?
  [ "$status" -eq 0 ] || dump
  exit "$status"
}
trap finish EXIT

echo "== load image"
kind load docker-image fedfleet:ci --name "$CLUSTER"

echo "== namespace $NS (Pod Security restricted)"
kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
kubectl label namespace "$NS" pod-security.kubernetes.io/enforce=restricted \
  pod-security.kubernetes.io/warn=restricted --overwrite

echo "== residency policy (7.10): node label, policy, namespace enforced"
kubectl label nodes --all fedfleet.io/residency=apac --overwrite
kubectl apply -f deploy/k8s/policies/residency.yaml
kubectl label namespace "$NS" fedfleet.io/residency-enforced=true --overwrite
# A site pod without a residency label must be refused (server dry run; the pod passes Pod Security
# "restricted", so a refusal comes from the policy). Retried: a new policy takes a moment to apply.
probe() {
  kubectl -n "$NS" apply --dry-run=server -f - 2>&1 <<'EOF' || true
apiVersion: v1
kind: Pod
metadata:
  name: residency-probe
  labels: { app.kubernetes.io/name: supernode }
spec:
  securityContext: { runAsNonRoot: true, runAsUser: 10001, seccompProfile: { type: RuntimeDefault } }
  containers:
    - name: probe
      image: fedfleet:ci
      imagePullPolicy: Never
      securityContext: { allowPrivilegeEscalation: false, capabilities: { drop: [ALL] } }
EOF
}
out=""
for _ in $(seq 1 15); do
  out="$(probe)"
  grep -q "no fedfleet.io/residency label" <<<"$out" && break
  sleep 2
done
grep -q "no fedfleet.io/residency label" <<<"$out" || { echo "!! residency policy not enforced: $out"; exit 1; }
echo "   a site pod without residency is refused"

echo "== install chart"
helm upgrade --install fft deploy/helm/fedfleet -n "$NS" --reset-values \
  -f deploy/helm/fedfleet/values-ci.yaml --wait --timeout 10m

echo "== helm test"
helm test fft -n "$NS"

echo "== submit run $RUN_NAME ($ROUNDS rounds)"
job="$(sed \
  -e "s/namespace: fedfleet-test/namespace: $NS/" \
  -e 's/image: fedfleet:dev/image: fedfleet:ci/' \
  -e 's/imagePullPolicy: IfNotPresent/imagePullPolicy: Never/' \
  -e "s/num-server-rounds=3/num-server-rounds=$ROUNDS min-nodes=$SITES round-timeout=300.0/" \
  -e "s/name: RUN_NAME, value: \"\"/name: RUN_NAME, value: \"$RUN_NAME\"/" \
  deploy/k8s/submit-job.yaml)"
# a sed that matched nothing must fail here, not later
for want in "namespace: $NS" "image: fedfleet:ci" "imagePullPolicy: Never" \
            "num-server-rounds=$ROUNDS min-nodes=$SITES round-timeout=300.0" "value: \"$RUN_NAME\""; do
  grep -qF -- "$want" <<<"$job" || { echo "!! substitution missing in the Job: $want"; exit 1; }
done
kubectl -n "$NS" delete job fedfleet-run --ignore-not-found
kubectl apply -f - <<<"$job"

echo "== wait for the Job (up to $JOB_TIMEOUT s)"
t0=$(date +%s)
while :; do
  ok=$(kubectl -n "$NS" get job fedfleet-run -o jsonpath='{.status.succeeded}')
  bad=$(kubectl -n "$NS" get job fedfleet-run -o jsonpath='{.status.failed}')
  [ "${ok:-0}" -ge 1 ] && break
  [ "${bad:-0}" -ge 1 ] && { echo "!! the run Job failed"; kubectl -n "$NS" logs job/fedfleet-run --tail=50 || true; exit 1; }
  [ $(( $(date +%s) - t0 )) -lt "$JOB_TIMEOUT" ] || { echo "!! the run Job did not finish in $JOB_TIMEOUT s"; exit 1; }
  sleep 10
done
echo "   Job complete after $(( $(date +%s) - t0 )) s"

echo "== check rounds.jsonl"
rows="$(kubectl -n "$NS" exec deploy/fft-superlink -- cat "/home/fedfleet/fedfleet-runs-$RUN_NAME/rounds.jsonl")"
ROWS="$rows" python3 - "$ROUNDS" "$SITES" "$WANT_ACC" "$ACC_TOL" <<'PY'
import json, math, os, sys
rounds, sites, want, tol = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
rows = [json.loads(x) for x in os.environ["ROWS"].splitlines() if x.strip()]
rows = [r for r in rows if "train_round_seconds" in r]      # drops the round-0 evaluation row
def fail(msg):
    print("!! " + msg); sys.exit(1)
if [r.get("round") for r in rows] != list(range(1, rounds + 1)):
    fail(f"rounds logged {[r.get('round') for r in rows]}, expected 1..{rounds}")
for r in rows:
    if r.get("nodes_replied") != sites:
        fail(f"round {r['round']}: {r.get('nodes_replied')} of {sites} sites replied")
    acc = r.get("global_acc")
    if not isinstance(acc, (int, float)) or not math.isfinite(acc):
        fail(f"round {r['round']}: global accuracy {acc!r}")
final = rows[-1]["global_acc"]
if abs(final - want) > tol:
    fail(f"round {rounds} accuracy {final:.4f}, expected {want} +/- {tol}")
print("   " + " / ".join(f"{r['global_acc']:.4f}" for r in rows) + f", {sites}/{sites} replies each round")
PY

echo "== cluster teardown (13.7): plan, then remove, then nothing may be left"
LOCAL=1 NS="$NS" RELEASE=fft scripts/teardown_cluster.sh || exit 1
LOCAL=1 NS="$NS" RELEASE=fft ARCHIVE_DIR="${RUNNER_TEMP:-/tmp}/k8s-archive" scripts/teardown_cluster.sh --yes || exit 1
ls "${RUNNER_TEMP:-/tmp}"/k8s-archive/*.tar.gz >/dev/null || { echo "!! no run archive written"; exit 1; }
tar tzf "${RUNNER_TEMP:-/tmp}"/k8s-archive/*.tar.gz | grep -q "rounds.jsonl" || { echo "!! the archive has no rounds.jsonl"; exit 1; }
left=$(kubectl -n "$NS" get deploy,svc,pvc -o name 2>/dev/null)
[ -z "$left" ] || { echo "!! left after teardown: $left"; exit 1; }
echo "ok"
