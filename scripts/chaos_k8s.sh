#!/usr/bin/env bash
# Task 9.1: Chaos Mesh pod-kill drills on the real cluster, run from the Mac.
#   scripts/chaos_k8s.sh site <name>        kill the site 2 pod after round 2 of a 6-round run
#   scripts/chaos_k8s.sh superlink <name>   kill the SuperLink pod after round 2, then resume
#   scripts/chaos_k8s.sh baseline <name>    the same run with no kill, to compare against
# Needs: cloud up, Chaos Mesh installed (deploy/k8s/chaos/README.md), the hybrid federation up and
# the Mac sites on the cluster (FEDFLEET_SITE_PORT=30092, deploy/k8s/PHASE4.md step 6).
# Only the cluster's pods are killed; the live SuperLink and its sites are not touched.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
AGG="${AGG:-fedfleet-agg}"
MODE="${1:-}"; NAME="${2:-}"; ROUNDS="${ROUNDS:-6}"; KILL_AFTER="${KILL_AFTER:-2}"
case "$MODE" in site|superlink|baseline) ;; *) sed -n '2,8p' "$0"; exit 1 ;; esac
[[ "$NAME" =~ ^[a-z0-9-]{1,40}$ ]] || { echo "name: lowercase letters, digits, dashes (max 40)"; exit 1; }

H() { ssh "ubuntu@$AGG" "fedfleet/deploy/k8s/chaos/agg_helper.sh $*"; }

echo "== copy deploy/k8s to the aggregator"
ssh "ubuntu@$AGG" 'mkdir -p fedfleet/deploy/k8s' || exit 1
rsync -a --exclude __pycache__ --exclude .pytest_cache --exclude .wrangler \
  deploy/k8s/ "ubuntu@$AGG:fedfleet/deploy/k8s/" || exit 1

echo "== checks"
n=$(H online 0)
echo "   sites online on the cluster SuperLink: $n (need 3)"
[ "${n:-0}" -ge 3 ] || { echo "!! not all 3 sites are online on the cluster; see PHASE4.md step 6"; exit 1; }
ssh "ubuntu@$AGG" "sudo k3s kubectl -n chaos-mesh get pods --no-headers" | awk '{print "   " $0}'
if ssh "ubuntu@$AGG" "sudo k3s kubectl -n fedfleet exec deploy/fedfleet-superlink -- test -e /home/fedfleet/fedfleet-runs-$NAME 2>/dev/null"; then
  echo "!! run folder fedfleet-runs-$NAME already exists on the cluster; pick a new name"; exit 1
fi

wait_rounds() {   # $1 = rounds to wait for; gives up after 15 min
  local r=0
  for _ in $(seq 1 180); do
    r=$(H rounds "$NAME"); r=${r:-0}
    [ "$r" -ge "$1" ] && { echo "   round $r logged"; return 0; }
    [ "$(H jobstatus)" = failed ] && { echo "!! run Job failed"; return 1; }
    sleep 5
  done
  echo "!! round $1 not reached in 15 min (at $r)"; return 1
}

wait_job() {   # until the Job succeeds or fails; gives up after 20 min
  local s=""
  for _ in $(seq 1 240); do
    s=$(H jobstatus)
    [ "$s" = succeeded ] && { echo "   Job succeeded"; return 0; }
    [ "$s" = failed ] && { echo "   Job failed"; return 1; }
    sleep 5
  done
  echo "!! Job still running after 20 min"; return 1
}

echo "== start $NAME ($ROUNDS rounds)"
H job "$NAME" "$ROUNDS" false
wait_rounds "$KILL_AFTER" || exit 1

if [ "$MODE" != baseline ]; then
  echo "== kill the $MODE pod (Chaos Mesh PodChaos), times from the moment it is applied"
  l0=$(wc -l < logs/site-0.log 2>/dev/null || echo 0); l1=$(wc -l < logs/site-1.log 2>/dev/null || echo 0)
  H kill "$MODE"
  if [ "$MODE" = superlink ]; then
    # Flower's own reconnect durations, counted from each site's first failed attempt.
    sleep 10
    tail -n +"$((l0 + 1))" logs/site-0.log 2>/dev/null | grep "Connection successful" | tail -1 | sed 's/^/   site 0: /'
    tail -n +"$((l1 + 1))" logs/site-1.log 2>/dev/null | grep "Connection successful" | tail -1 | sed 's/^/   site 1: /'
  fi
fi

if [ "$MODE" = superlink ]; then
  # The ServerApp of the run died with the pod; resume it from the last checkpoint (same name).
  echo "== resume $NAME from its checkpoint"
  sleep 5
  H job "$NAME" "$ROUNDS" true
fi

echo "== wait for the run to finish"
wait_job
echo "== rounds of $NAME"
H table "$NAME"
H cleanup >/dev/null
echo "== done. Compare the accuracies with an undisturbed run of the same rounds (same seed)."
