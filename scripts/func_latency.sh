#!/usr/bin/env bash
# Serverless measurement (task 12.3): latency of the round-report Azure Function, cold and warm,
# and the list price of its execution. Run from the Mac after `az login`.
#
#   scripts/func_latency.sh warm [N]     N requests back to back (default 10)
#   scripts/func_latency.sh cold         one request; run it after at least 30 min with no request
#   scripts/func_latency.sh price        the Function's list prices in East Asia (Retail Prices API)
#   scripts/func_latency.sh summary      cold and warm figures from logs/func-latency.csv
#
# The function key is fetched with az and passed to curl on stdin, so it never appears in the
# terminal, the process list or the log. Each request asks for the JSON report of one run
# (RUN, default fedfleet-runs-live) so the work per request is the same every time.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
APP="${AZ_FUNCTION_APP:-fedfleet-report-429}"
RG="${AZ_RESOURCE_GROUP:-fedfleet-rg}"
RUN="${RUN:-fedfleet-runs-live}"
LOG=logs/func-latency.csv
STATE=logs/.func-last-request
mkdir -p logs
[ -f "$LOG" ] || echo "utc,mode,idle_s,http,connect_s,ttfb_s,total_s,bytes" > "$LOG"

setup() {
  # az functionapp show leaves defaultHostName empty for Flex Consumption apps; the resource view has it
  HOST=$(az resource show -g "$RG" -n "$APP" --resource-type Microsoft.Web/sites \
    --query properties.defaultHostName -o tsv) || exit 1
  KEY=$(az functionapp function keys list -g "$RG" -n "$APP" --function-name report --query default -o tsv) || exit 1
  [ -n "$HOST" ] && [ -n "$KEY" ] || { echo "could not read the host name or the function key"; exit 1; }
}

one() {   # $1 = mode
  local now idle out
  now=$(date +%s)
  idle=""; [ -f "$STATE" ] && idle=$(( now - $(cat "$STATE") ))
  out=$(printf 'url = "https://%s/api/report?code=%s&format=json&run=%s"\n' "$HOST" "$KEY" "$RUN" \
    | curl -s -K - -o /dev/null -A "fedfleet-func-latency/1.0" \
      -w '%{http_code},%{time_connect},%{time_starttransfer},%{time_total},%{size_download}')
  echo "$now" > "$STATE"
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ),$1,$idle,$out" >> "$LOG"
  echo "   $1  idle ${idle:-?} s  -> http,connect,ttfb,total,bytes = $out"
}

case "${1:-}" in
  warm)
    setup
    n="${2:-10}"
    one warm-first
    for _ in $(seq 2 "$n"); do one warm; done ;;
  cold)
    setup
    if [ -f "$STATE" ] && [ $(( $(date +%s) - $(cat "$STATE") )) -lt 1800 ]; then
      echo "note: the last request was under 30 min ago, so this may not be a cold start"
    fi
    one cold ;;
  price)
    curl -s -A "fedfleet-func-latency/1.0" -G "https://prices.azure.com/api/retail/prices" \
      --data-urlencode "\$filter=serviceName eq 'Functions' and armRegionName eq 'eastasia' and priceType eq 'Consumption'" \
      | python3 -c '
import json, sys
for i in json.load(sys.stdin).get("Items", []):
    sku, meter, price, unit = i["skuName"], i["meterName"], i["retailPrice"], i["unitOfMeasure"]
    print(f"{sku:28s} {meter:40s} {price:>12} {unit}")' ;;
  summary)
    python3 - "$LOG" <<'PY'
import csv, statistics, sys
rows = list(csv.DictReader(open(sys.argv[1])))
for mode in ("cold", "warm-first", "warm"):
    t = [float(r["total_s"]) for r in rows if r["mode"] == mode and r["http"] == "200"]
    if t:
        print(f"{mode:10s} n={len(t):3d}  median {statistics.median(t):6.2f} s  min {min(t):6.2f}  max {max(t):6.2f}")
bad = [r for r in rows if r["http"] != "200"]
print(f"non-200 answers: {len(bad)}")
PY
    ;;
  *) sed -n '2,13p' "$0"; exit 1 ;;
esac
