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

kill_and_time() {   # $1 = site | superlink; prints each time as soon as it is seen
  local mode="$1" sel file target old t0 t_new="" t_ready="" t_any="" t_done="" pods since deadline
  case "$mode" in
    site) sel="app.kubernetes.io/name=supernode,fedfleet.io/site=site2"; file=podkill-site2; target=1 ;;
    superlink) sel="app.kubernetes.io/name=superlink"; file=podkill-superlink; target=3 ;;
    *) echo "mode: site or superlink"; exit 1 ;;
  esac
  old=$($K get pod -l "$sel" -o jsonpath='{.items[0].metadata.name}')
  $K delete podchaos "$file" --ignore-not-found >/dev/null
  t0=$(now)
  since=$(date -u -d "@${t0%.*}" +%Y-%m-%dT%H:%M:%SZ)
  deadline=$(( ${t0%.*} + 300 ))
  sudo k3s kubectl apply -f "deploy/k8s/chaos/$file.yaml" >/dev/null
  echo "T0 $t0 PodChaos $file applied (killing $old)"
  mark() { awk -v n="$1" -v t="$2" -v z="$t0" 'BEGIN { printf "   %-34s +%.1f s\n", n, t - z }'; }
  while [ "$(date +%s)" -lt "$deadline" ]; do
    pods=$($K get pod -l "$sel" -o jsonpath='{range .items[*]}{.metadata.name} {.metadata.deletionTimestamp} {.status.containerStatuses[0].ready}{"\n"}{end}' 2>/dev/null)
    if [ -z "$t_new" ] && echo "$pods" | awk -v o="$old" '$1 != o {f=1} END {exit !f}'; then t_new=$(now); mark "new pod created" "$t_new"; fi
    if [ -z "$t_ready" ] && echo "$pods" | awk -v o="$old" '$1 != o && NF == 2 && $2 == "true" {f=1} END {exit !f}'; then t_ready=$(now); mark "new pod Ready" "$t_ready"; fi
    if [ -n "$t_ready" ]; then
      if [ -z "$t_any" ] && [ "$(online 0)" -ge "$target" ] 2>/dev/null; then t_any=$(now); mark "$target site(s) listed online" "$t_any"; fi
      if [ "$mode" = site ]; then
        # A restarted site process registers again, so its online-at moves past T0.
        if [ "$(online "$t0")" -ge 1 ] 2>/dev/null; then t_done=$(now); mark "site 2 reconnected (online-at)" "$t_done"; break; fi
      else
        # After a SuperLink restart Flower keeps each site's old online-at (same database), so
        # reconnection is read from the site 2 pod's own log; chaos_k8s.sh reads the Mac sites' logs.
        if $K logs deploy/fedfleet-supernode-site2 --since-time="$since" 2>/dev/null | grep -q "Connection successful"; then
          t_done=$(now); mark "site 2 reconnected (its log)" "$t_done"
          $K logs deploy/fedfleet-supernode-site2 --since-time="$since" 2>/dev/null | grep "Connection successful" | tail -1 | sed 's/^/   site 2: /'
          break
        fi
      fi
    fi
    sleep 0.5
  done
  [ -z "$t_done" ] && echo "   (stopped timing after 5 min; anything not shown above was not seen)"
  return 0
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
