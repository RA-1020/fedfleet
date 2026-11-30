#!/usr/bin/env bash
# Runs ON the aggregator for scripts/chaos_k8s.sh (task 9.1); all times are this machine's clock.
#   agg_helper.sh online [since]        sites online whose online-at is at or after <since> (epoch s)
#   agg_helper.sh rounds <name>         training rounds logged in ~/fedfleet-runs-<name> (in the pod)
#   agg_helper.sh table <name>          round, accuracy, seconds, replies
#   agg_helper.sh job <name> <rounds> <resume>   (re)submit the run Job
#   agg_helper.sh jobstatus             active / succeeded / failed
#   agg_helper.sh kill site|superlink   apply the PodChaos and time the recovery
#   agg_helper.sh cleanup               delete the PodChaos objects
set -uo pipefail
cd "$(dirname "$0")/../../.." || exit 1
K="sudo k3s kubectl -n fedfleet"
IMAGE_TAG="${IMAGE_TAG:-sha-3246273}"
now() { date +%s.%N; }

online() {   # count of online sites with online-at >= $1 (0 if the SuperLink is unreachable)
  local since="${1:-0}"
  $K exec deploy/fedfleet-superlink -- sh -c 'd=/tmp/reg; mkdir -p $d
    printf "[superlink.local]\naddress = \"127.0.0.1:8000\"\nroot-certificates = \"/tls/ca.pem\"\n" > $d/config.toml
    FLWR_HOME=$d flwr supernode ls local --format json' 2>/dev/null | python3 -c '
import json, sys
from datetime import datetime
since = float(sys.argv[1])
try:
    nodes = json.load(sys.stdin).get("nodes", [])
except Exception:
    print(0); sys.exit()
n = 0
for x in nodes:
    if x.get("status") != "online":
        continue
    at = x.get("online-at") or ""
    try:
        t = datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp()
    except ValueError:
        continue
    n += t >= since
print(n)' "$since"
}

rounds() {
  $K exec deploy/fedfleet-superlink -- cat "/home/fedfleet/fedfleet-runs-$1/rounds.jsonl" 2>/dev/null \
    | grep -c train_round_seconds || true
}

table() {
  $K exec deploy/fedfleet-superlink -- cat "/home/fedfleet/fedfleet-runs-$1/rounds.jsonl" 2>/dev/null | python3 -c '
import json, sys
for l in sys.stdin:
    r = json.loads(l)
    if r.get("event") == "resumed":
        print("   resumed from round", r.get("resumed_from_round"), "acc", r.get("global_acc"))
    elif "train_round_seconds" in r:
        n, acc, sec = r["round"], r.get("global_acc"), r["train_round_seconds"]
        rep, ask = r.get("nodes_replied"), r.get("nodes_asked")
        print(f"   round {n:2d}  acc {acc}  {sec:6.1f} s  replies {rep}/{ask}")'
}

job() {
  $K delete job fedfleet-run --ignore-not-found --wait=true >/dev/null
  sed "s/@RUN_NAME@/$1/; s/@ROUNDS@/$2/; s/@RESUME@/$3/; s/fedfleet:sha-[0-9a-f]*/fedfleet:$IMAGE_TAG/" \
    deploy/k8s/submit-job-real.yaml | sudo k3s kubectl apply -f - >/dev/null
  echo "job submitted: $1, $2 rounds, resume=$3"
}

jobstatus() {   # fields can be empty, so label them before splitting
  $K get job fedfleet-run -o jsonpath='s={.status.succeeded} f={.status.failed}' 2>/dev/null | awk '
    { if ($0 ~ /s=1/) print "succeeded"; else if ($0 ~ /f=[1-9]/) print "failed"; else print "active" }'
}

kill_and_time() {   # $1 = site | superlink
  local mode="$1" sel file target old t0 t_new="" t_ready="" t_any="" t_online="" n pods
  case "$mode" in
    site) sel="app.kubernetes.io/name=supernode,fedfleet.io/site=site2"; file=podkill-site2; target=1 ;;
    superlink) sel="app.kubernetes.io/name=superlink"; file=podkill-superlink; target=3 ;;
    *) echo "mode: site or superlink"; exit 1 ;;
  esac
  old=$($K get pod -l "$sel" -o jsonpath='{.items[0].metadata.name}')
  $K delete podchaos "$file" --ignore-not-found >/dev/null
  t0=$(now)
  sudo k3s kubectl apply -f "deploy/k8s/chaos/$file.yaml" >/dev/null
  echo "T0 $t0 PodChaos $file applied (killing $old)"
  for _ in $(seq 1 600); do
    pods=$($K get pod -l "$sel" -o jsonpath='{range .items[*]}{.metadata.name} {.metadata.deletionTimestamp} {.status.containerStatuses[0].ready}{"\n"}{end}' 2>/dev/null)
    if [ -z "$t_new" ] && echo "$pods" | awk -v o="$old" '$1 != o {f=1} END {exit !f}'; then t_new=$(now); fi
    if [ -z "$t_ready" ] && echo "$pods" | awk -v o="$old" '$1 != o && NF == 2 && $2 == "true" {f=1} END {exit !f}'; then t_ready=$(now); fi
    if [ -n "$t_ready" ]; then
      # Two readings: sites listed online at all (Flower may keep a node "online" until its
      # heartbeat times out), and sites whose online-at is after the kill (a real reconnect).
      [ -z "$t_any" ] && [ "$(online 0)" -ge "$target" ] 2>/dev/null && t_any=$(now)
      n=$(online "$t0")
      if [ "${n:-0}" -ge "$target" ]; then t_online=$(now); break; fi
    fi
    sleep 0.5
  done
  python3 - "$t0" "${t_new:-0}" "${t_ready:-0}" "${t_any:-0}" "${t_online:-0}" "$target" <<'PY'
import sys
t0, a, b, c, d = map(float, sys.argv[1:6])
k = sys.argv[6]
for name, t in (("new pod created", a), ("new pod Ready", b), (f"{k} listed online", c),
                (f"{k} reconnected (online-at)", d)):
    print(f"   {name:30s} {'- (not seen within 5 min)' if t == 0 else f'+{t - t0:.1f} s'}")
PY
}

case "${1:-}" in
  online) online "${2:-0}" ;;
  rounds) rounds "$2" ;;
  table) table "$2" ;;
  job) job "$2" "$3" "$4" ;;
  jobstatus) jobstatus ;;
  kill) kill_and_time "$2" ;;
  now) now ;;
  cleanup) $K delete podchaos podkill-site2 podkill-superlink --ignore-not-found ;;
  *) sed -n '2,10p' "$0"; exit 1 ;;
esac
