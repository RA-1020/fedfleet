#!/usr/bin/env bash
# D3 section 3.3: one load level, run ON the aggregator:
#
#   ~/fedfleet/scripts/d3_load.sh /path/to/k6 low|normal|peak|stress [seconds]
#
# Levels (console users = open console tabs, deploy/loadtest/d3_levels.js; training = runs started
# from the console beforehand):
#   low     2 users,   no training run    (the default 180 s)
#   normal  10 users,  one training run in progress
#   peak    50 users,  one training run in progress
#   stress  100 users, no training run    (finds the API's limit)
# For normal and peak, start the run first (console, New run) and start this once its first round
# is logged; the script refuses without a run in progress, and refuses to run low or stress
# during one (set ALLOW_ANY_RUN=1 to skip either check).
#
# Records every 5 s: vmstat (CPU), machine memory in use, and the memory of the control API and
# the SuperLink services (their whole cgroups, so the SuperLink's run processes count). Saves the
# overview before and after (sites online, Azure power), k6's summary, and the rounds of the run
# in progress. Output: ~/fedfleet-loadtest/d3-<level>-<time>/; then prints the level's row
# (scripts/d3_table.py). The origin key is read from the service's EnvironmentFile into this
# process only (k6 gets it in its environment, curl from a mode-600 header file); never printed.
set -uo pipefail
K6="${1:-}"; LEVEL="${2:-}"; SECONDS_="${3:-180}"
[ -x "$K6" ] || { echo "usage: $0 /path/to/k6 low|normal|peak|stress [seconds]"; exit 2; }
case "$LEVEL" in
  low) USERS=2; WANT_RUN=0 ;; normal) USERS=10; WANT_RUN=1 ;;
  peak) USERS=50; WANT_RUN=1 ;; stress) USERS=100; WANT_RUN=0 ;;
  *) echo "level: low, normal, peak or stress"; exit 2 ;;
esac
[[ "$SECONDS_" =~ ^[0-9]+$ ]] && [ "$SECONDS_" -ge 30 ] && [ "$SECONDS_" -le 900 ] \
  || { echo "seconds: 30 to 900"; exit 2; }
cd "$(dirname "$0")/.." || exit 1
OUT="$HOME/fedfleet-loadtest/d3-$LEVEL-$(date +%Y%m%d-%H%M)"
[ -e "$OUT" ] && { echo "$OUT exists; wait a minute"; exit 1; }

echo "== checks"
running=$(~/fedfleet/.venv/bin/flwr ls fedfleet-vm --format json 2>/dev/null | python3 -c '
import json, sys
try:
    runs = json.load(sys.stdin).get("runs", [])
except Exception:
    print("?"); sys.exit()
print(sum(str(r.get("status", "")).startswith("running") for r in runs))')
case "$running" in
  "?"|"") echo "!! could not read the run list; not starting"; exit 1 ;;
esac
echo "   runs in progress: $running"
if [ "${ALLOW_ANY_RUN:-0}" != 1 ]; then
  if [ "$WANT_RUN" = 1 ] && [ "$running" -lt 1 ]; then
    echo "!! level $LEVEL needs a training run in progress: start one from the console first"; exit 1
  fi
  if [ "$WANT_RUN" = 0 ] && [ "$running" -gt 0 ]; then
    echo "!! level $LEVEL is measured without training: wait for the run to finish"; exit 1
  fi
fi
curl -s -o /dev/null -w '   /healthz %{http_code}\n' http://127.0.0.1:8088/healthz

key_line=$(sudo -n grep '^FEDFLEET_ORIGIN_KEY=' /etc/fedfleet/control-api.env 2>/dev/null) \
  || { echo "!! cannot read FEDFLEET_ORIGIN_KEY from /etc/fedfleet/control-api.env"; exit 1; }
FEDFLEET_ORIGIN_KEY="${key_line#FEDFLEET_ORIGIN_KEY=}"
FEDFLEET_ORIGIN_KEY="${FEDFLEET_ORIGIN_KEY%\"}"; FEDFLEET_ORIGIN_KEY="${FEDFLEET_ORIGIN_KEY#\"}"
export FEDFLEET_ORIGIN_KEY
unset key_line
mkdir -p "$OUT"
hdr=$(mktemp); chmod 600 "$hdr"
printf 'X-FedFleet-Origin-Key: %s\nUser-Agent: fedfleet-d3-load/1.0\n' "$FEDFLEET_ORIGIN_KEY" > "$hdr"
api() { curl -s --max-time 30 -H @"$hdr" "http://127.0.0.1:8088$1"; }

api /overview > "$OUT/overview_before.json"
start=$(date +%s)
echo "== monitoring every 5 s"
vmstat -n -t 5 > "$OUT/vmstat.log" 2>&1 &
vm=$!
( while sleep 5; do
    used=$(free -m | awk '/^Mem:/ {print $3}')
    a=$(systemctl show -p MemoryCurrent --value fedfleet-control-api)
    s=$(systemctl show -p MemoryCurrent --value fedfleet-superlink)
    printf '%s %s %s %s\n' "$(date +%s)" "$used" "$a" "$s"
  done ) > "$OUT/memory.log" &
mem=$!
trap 'kill "$vm" "$mem" 2>/dev/null; rm -f "$hdr"' EXIT

echo "== k6: $USERS console users for $SECONDS_ s"
FEDFLEET_USERS="$USERS" FEDFLEET_SECONDS="$SECONDS_" \
  "$K6" run --quiet --no-usage-report --summary-export "$OUT/summary.json" deploy/loadtest/d3_levels.js > "$OUT/k6.log" 2>&1
status=$?
end=$(date +%s)
sleep 1
kill "$vm" "$mem" 2>/dev/null

api /overview > "$OUT/overview_after.json"
run=$(python3 - "$OUT/overview_after.json" <<'EOF'
import json, sys
try:
    runs = json.load(open(sys.argv[1])).get("runs", [])
except Exception:
    runs = []
live = [r for r in runs if r.get("stoppable") and r.get("state") != "queued"]
print(live[0]["run"] if live else (runs[0]["run"] if runs else ""))
EOF
)
[ -n "$run" ] && api "/metrics/$run" > "$OUT/metrics.json"
printf '{"level": "%s", "users": %s, "seconds": %s, "start": %s, "end": %s, "runs_in_progress": %s, "run": "%s", "k6_exit": %s}\n' \
  "$LEVEL" "$USERS" "$SECONDS_" "$start" "$end" "$running" "$run" "$status" > "$OUT/meta.json"

echo "== afterwards"
curl -s -o /dev/null -w '   /healthz %{http_code}\n' http://127.0.0.1:8088/healthz
systemctl is-active fedfleet-control-api fedfleet-superlink | paste -sd ' ' | sed 's/^/   control-api, superlink: /'
python3 scripts/d3_table.py "$OUT"
echo "   results: $OUT (k6 exit $status)"
exit "$status"
