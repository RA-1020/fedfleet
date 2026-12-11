#!/usr/bin/env bash
# Integration test (task 15.2): a real federation on this machine, plain and with SecAgg+,
# checked by scripts/ci_check_runs.py. Used by CI on every pull request; runs anywhere.
#
#   scripts/ci_federation.sh [rounds] [sites]        (default 2 rounds, 3 sites)
#
# One insecure SuperLink and <sites> SuperNodes as processes on 127.0.0.1, synthetic data
# (data-path empty), everything in a temporary folder that is removed afterwards. Nothing here
# touches ~/.flwr, ~/fedfleet-runs or the live system. Exit code 0 only if both runs complete
# and the checks pass.
set -euo pipefail
cd "$(dirname "$0")/.."
ROUNDS="${1:-2}"; SITES="${2:-3}"
[[ "$ROUNDS" =~ ^[0-9]+$ && "$SITES" =~ ^[0-9]+$ ]] || { echo "usage: $0 [rounds] [sites]"; exit 2; }
RUN_TIMEOUT="${RUN_TIMEOUT:-900}"   # seconds per run

WORK="$(mktemp -d)"
export FLWR_DISABLE_RUNTIME_DEPENDENCY_INSTALLATION=1
export FLWR_HOME="$WORK/flwr"
mkdir -p "$FLWR_HOME" "$WORK/logs" "$WORK/runs"
printf '[superlink.ci]\naddress = "127.0.0.1:8000"\ninsecure = true\n' > "$FLWR_HOME/config.toml"

pids=()
# A process and everything it started (a SuperNode starts its own app processes).
tree() { local c; for c in $(pgrep -P "$1" 2>/dev/null); do tree "$c"; done; echo "$1"; }
finish() {
  status=$?
  # Stop politely, give it 15 s, then force. A SuperNode can hang while shutting down, and an
  # unbounded `wait` then held the CI step open until the job's time limit after every check had
  # passed (main, 11 Dec 2026, run 48761982897).
  all=$(for p in "${pids[@]}"; do tree "$p"; done) || true
  kill $all 2>/dev/null || true
  for _ in $(seq 1 30); do
    alive=$(for p in $all; do if kill -0 "$p" 2>/dev/null; then echo "$p"; fi; done)
    [ -z "$alive" ] && break
    sleep 0.5
  done
  if [ -n "${alive:-}" ]; then
    echo "== forcing stop of: $(ps -o comm= -p "$(echo $alive | tr ' ' ',')" 2>/dev/null | tr '\n' ' ')"
    kill -9 $alive 2>/dev/null || true
  fi
  wait 2>/dev/null || true
  if [ "$status" -ne 0 ]; then
    echo "== logs (last lines)"
    for f in "$WORK"/logs/*.log; do echo "--- $f"; tail -25 "$f"; done
  fi
  if [ -n "${KEEP_WORK:-}" ]; then echo "kept $WORK"; else rm -rf "$WORK"; fi
  exit "$status"
}
trap finish EXIT

wait_port() {   # $1 = port, $2 = what
  for _ in $(seq 1 60); do
    python3 -c "import socket,sys; socket.create_connection(('127.0.0.1', int(sys.argv[1])), 1)" "$1" 2>/dev/null && return 0
    sleep 1
  done
  echo "!! $2 did not open port $1"; return 1
}

echo "== aggregator"
(cd "$WORK" && exec flower-superlink --insecure) > "$WORK/logs/superlink.log" 2>&1 &
pids+=($!)
wait_port 9092 "SuperLink (fleet)"
wait_port 8000 "SuperLink (control)"

echo "== $SITES sites, each with its own policy file"
# A model description (task model-spec) and a small synthetic .npz dataset per site. Every site
# but the last approves the description; the last has not, so it must refuse with its reason.
cat > "$WORK/model.json" <<'JSON'
{"name": "ci-mlp", "input": [4], "classes": ["no", "yes"], "lr": 0.01,
 "layers": [{"type": "linear", "out": 16}, {"type": "relu"}, {"type": "linear", "out": 2}]}
JSON
for ((i = 0; i < SITES; i++)); do
  mkdir -p "$WORK/site-$i"
  python3 -I - "$WORK/site-$i/tab.npz" "$i" <<'PY'
import sys, numpy as np
rng = np.random.default_rng(int(sys.argv[2])); y = rng.integers(0, 2, 300)
np.savez(sys.argv[1], x=(rng.normal(size=(300, 4)) + y[:, None] * 1.5).astype(np.float32), y=y)
PY
  P="$WORK/site-$i/policy.json"
  python3 -m fedfleet.site_cli --policy "$P" init --name "site-$i" --allow-builtin >/dev/null
  python3 -m fedfleet.site_cli --policy "$P" add-dataset tab "$WORK/site-$i/tab.npz" --format npz >/dev/null
  if [ "$i" -lt $((SITES - 1)) ]; then
    python3 -m fedfleet.site_cli --policy "$P" approve "$WORK/model.json" --yes >/dev/null
  fi
done
SPEC="'$(python3 -c 'import sys; from fedfleet.spec import check; print(check(open(sys.argv[1]).read())["json"])' "$WORK/model.json")'"
for ((i = 0; i < SITES; i++)); do
  FLWR_HOME="$WORK/site-$i" flower-supernode --insecure --superlink 127.0.0.1:9092 \
    --node-config "partition-id=$i num-partitions=$SITES policy-path=\"$WORK/site-$i/policy.json\"" --port $((9094 + i)) \
    > "$WORK/logs/site-$i.log" 2>&1 < /dev/null &
  pids+=($!)
done

online() {
  flwr supernode ls ci --format json 2>/dev/null \
    | python3 -c 'import json,sys; print(sum(1 for n in json.load(sys.stdin).get("nodes", []) if str(n.get("status","")).lower()=="online"))' \
    2>/dev/null || echo 0
}
for _ in $(seq 1 60); do [ "$(online)" -ge "$SITES" ] && break; sleep 2; done
[ "$(online)" -ge "$SITES" ] || { echo "!! only $(online) of $SITES sites registered"; exit 1; }
echo "   $SITES sites online"

run() {   # $1 = name, $2 = extra run config, $3 = min-nodes (default: all sites)
  local name="$1" cfg out run_id t0 status
  cfg="num-server-rounds=$ROUNDS min-nodes=${3:-$SITES} round-timeout=300.0 metrics-dir='$WORK/runs/$name' $2"
  echo "== run $name ($cfg)"
  out=$(flwr run . ci --run-config "$cfg" 2>&1) || { echo "$out"; return 1; }
  run_id=$(sed -n 's/.*Successfully started run \([0-9][0-9]*\).*/\1/p' <<<"$out" | head -1)
  [ -n "$run_id" ] || { echo "$out"; echo "!! no run id"; return 1; }
  t0=$(date +%s)
  while :; do
    status=$(flwr ls ci --run-id "$run_id" --format json 2>/dev/null \
      | python3 -c 'import json,sys; r=json.load(sys.stdin)["runs"][0]; print(r["status"], "|", r.get("status-details",""))' \
      2>/dev/null || echo "unknown |")
    case "$status" in
      finished:completed*) echo "   run $run_id: $status ($(( $(date +%s) - t0 )) s)"; return 0 ;;
      finished:*) echo "!! run $run_id: $status"; return 1 ;;
    esac
    [ $(( $(date +%s) - t0 )) -lt "$RUN_TIMEOUT" ] || { echo "!! run $run_id still $status after $RUN_TIMEOUT s"; return 1; }
    sleep 3
  done
}

run plain ""
run secagg "secagg=true"
run cifar "task='cifar10-cnn' compression='int8'"   # second task plug-in, synthetic images
# Third task kind: a model description on each site's own data; the last site has not approved it.
run spec "task='model-spec' model-spec=$SPEC dataset='tab' lr=0.01" $((SITES - 1))

echo "== checks"
python3 scripts/ci_check_runs.py --rounds "$ROUNDS" --sites "$SITES" "$WORK/runs/plain" "$WORK/runs/secagg" \
  --task-run "$WORK/runs/cifar:cifar10-cnn" \
  --task-run "$WORK/runs/spec:model-spec:$((SITES - 1)):has not approved"
