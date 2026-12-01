#!/usr/bin/env bash
# Load test of the control API (task 15.3), run ON the aggregator:
#
#   ~/fedfleet/scripts/loadtest_api.sh /path/to/k6 [tag]
#
# Runs deploy/loadtest/control_api.js against 127.0.0.1:8088 (1, 10, 50 and 100 concurrent
# callers, 45 s each, read-only routes) and records the machine's load while it runs.
# Refuses to start while a run is active. The origin key is read from the service's
# EnvironmentFile into this process's environment only; it is never printed or written.
# Output: ~/fedfleet-loadtest/<tag>/ (k6 summary JSON, k6 output, vmstat, control API memory).
set -uo pipefail
K6="${1:-}"; TAG="${2:-a}"
[ -x "$K6" ] || { echo "usage: $0 /path/to/k6 [tag]"; exit 2; }
[[ "$TAG" =~ ^[a-z0-9-]{1,20}$ ]] || { echo "tag: lowercase letters, digits, dashes"; exit 2; }
cd "$(dirname "$0")/.." || exit 1
OUT="$HOME/fedfleet-loadtest/$TAG"
[ -e "$OUT" ] && { echo "$OUT exists; pick another tag"; exit 1; }

echo "== checks"
# Unfinished runs in Flower's list. A run whose aggregator was killed in an old drill can stay
# "running" for ever; if every unfinished run listed is old, set ALLOW_UNFINISHED=1 to go on.
unfinished=$(~/fedfleet/.venv/bin/flwr ls fedfleet-vm --format json 2>/dev/null | python3 -c '
import json, sys
try:
    runs = json.load(sys.stdin).get("runs", [])
except Exception:
    print("?"); sys.exit()
for r in runs:
    if not str(r.get("status", "")).startswith("finished"):
        print(r.get("run-id"), r.get("status"), r.get("created-at", ""), r.get("run-config", {}).get("metrics-dir", ""))')
if [ "$unfinished" = "?" ]; then
  echo "!! could not read the run list; not starting"; exit 1
elif [ -n "$unfinished" ]; then
  echo "   unfinished runs:"; printf '      %s\n' "$unfinished"
  [ "${ALLOW_UNFINISHED:-0}" = 1 ] || { echo "!! not starting; if these are old, run again with ALLOW_UNFINISHED=1"; exit 1; }
else
  echo "   no active run"
fi
curl -s -o /dev/null -w '   /healthz %{http_code}\n' http://127.0.0.1:8088/healthz

key_line=$(sudo -n grep '^FEDFLEET_ORIGIN_KEY=' /etc/fedfleet/control-api.env 2>/dev/null \
           || grep '^FEDFLEET_ORIGIN_KEY=' /etc/fedfleet/control-api.env 2>/dev/null) \
  || { echo "!! cannot read FEDFLEET_ORIGIN_KEY from /etc/fedfleet/control-api.env"; exit 1; }
FEDFLEET_ORIGIN_KEY="${key_line#FEDFLEET_ORIGIN_KEY=}"
FEDFLEET_ORIGIN_KEY="${FEDFLEET_ORIGIN_KEY%\"}"; FEDFLEET_ORIGIN_KEY="${FEDFLEET_ORIGIN_KEY#\"}"
export FEDFLEET_ORIGIN_KEY
unset key_line
echo "   origin key loaded (${#FEDFLEET_ORIGIN_KEY} characters)"

mkdir -p "$OUT"
api_pid=$(systemctl show -p MainPID --value fedfleet-control-api)
echo "== monitoring (vmstat every 5 s, control API memory every 5 s; pid $api_pid)"
vmstat -t 5 > "$OUT/vmstat.log" 2>&1 &
vm=$!
( while sleep 5; do printf '%s %s\n' "$(date +%T)" "$(ps -o rss= -p "$api_pid" 2>/dev/null)"; done ) > "$OUT/api_rss_kb.log" &
rss=$!
trap 'kill "$vm" "$rss" 2>/dev/null' EXIT

echo "== k6 (about 3.5 minutes)"
"$K6" run --quiet --summary-export "$OUT/summary.json" deploy/loadtest/control_api.js 2>&1 | tee "$OUT/k6.log"
status=${PIPESTATUS[0]}

echo "== afterwards"
curl -s -o /dev/null -w '   /healthz %{http_code}\n' http://127.0.0.1:8088/healthz
systemctl is-active fedfleet-control-api fedfleet-superlink | paste -sd ' ' | sed 's/^/   control-api, superlink: /'
echo "   peak run queue (r) and lowest idle CPU (id) during the test:"
# vmstat repeats its header lines; only rows that start with a number are samples
awk '$1 ~ /^[0-9]+$/ { if ($1 + 0 > r + 0) r = $1; if (id == "" || $15 + 0 < id + 0) id = $15 } END { print "   r=" r ", id=" id "%" }' "$OUT/vmstat.log"
echo "   control API memory, first and highest (KB):"
awk 'NR == 1 { f = $2 } { if ($2 > m) m = $2 } END { print "   " f " -> " m }' "$OUT/api_rss_kb.log"
echo "   results: $OUT (k6 exit $status)"
exit "$status"
