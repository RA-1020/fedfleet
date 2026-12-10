#!/usr/bin/env bash
# E6 overnight, unattended (task 14.6): the spike pattern (tag s1) and a second repetition of the
# steady pattern (tag b), each for always-on, lag and lead, then the reports and cloud_down.
# Run from the Mac, in ~/fedfleet, plugged in, lid OPEN, on a network that stays up:
#
#     caffeinate -i -s scripts/e6_overnight.sh
#
# About 4.5 hours of experiments. The controller counts every VM minute of the UTC day against its
# budget (360 min), so if today's minutes are already high the lag and lead experiments wait for
# the next UTC day (05:00 in Pakistan) and the night ends later; the always-on ones run first.
# While it runs the cluster's site 2 pod is scaled to 0, so the Azure VM carries only what it
# carried for tag a (plus the k3s agent, which joined after tag a). Ctrl-C stops everything and
# brings the cloud down.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
AGG="${AGG:-fedfleet-agg}"
mkdir -p logs
LOG="logs/e6-overnight-$(date +%Y%m%d-%H%M).log"
exec > >(tee -a "$LOG") 2>&1
PY=python3; [ -x .venv/bin/python ] && PY=.venv/bin/python
SPIKE=(--pattern spike --requests 6 --burst 3 --gap 240 --interval 1200)

say() { echo "$(date +%H:%M:%S) == $*"; }

finish() {
  say "cleaning up"
  ssh "ubuntu@$AGG" 'rm -f ~/fedfleet-elastic/schedule.json ~/fedfleet-elastic/strategy.json' || true
  scripts/cloud_down.sh || true
  ssh "ubuntu@$AGG" 'sudo k3s kubectl -n fedfleet scale deploy/fedfleet-supernode-site2 --replicas=1' >/dev/null || true
  say "log: $LOG"
}
trap 'say "interrupted"; finish; exit 1' INT TERM

say "checks"
[ -f "$HOME/.fedfleet-api-token" ] || [ -f "$HOME/.fedfleet-access-client-id" ] \
  || { echo "no gateway credentials (API token or Access service token)"; exit 1; }
az account show --output none || { echo "az is not logged in (az login)"; exit 1; }
ssh -o ConnectTimeout=20 "ubuntu@$AGG" true || { echo "cannot reach $AGG"; exit 1; }
for t in s1 b; do
  for s in always-on lag lead; do
    [ -e "logs/e6-$s-$t.json" ] && { echo "logs/e6-$s-$t.json exists; move it or change the tags"; exit 1; }
  done
done
ssh "ubuntu@$AGG" "python3 -c \"import json; s=json.load(open('/home/ubuntu/fedfleet-elastic/state.json')); print('   controller: VM minutes today (UTC)', s.get('vm_minutes_today'), '| power', s.get('vm_power'))\"" || true
ssh "ubuntu@$AGG" 'sudo k3s kubectl -n fedfleet scale deploy/fedfleet-supernode-site2 --replicas=0' || exit 1

run() {   # strategy tag [extra args...]
  local s="$1" t="$2"; shift 2
  say "E6 $s tag $t"
  "$PY" scripts/e6_run.py "$s" --tag "$t" "$@" || say "!! E6 $s tag $t did not finish (see above); carrying on"
}

# always-on first: cloud_up holds the VM, so they do not depend on the controller's budget.
run always-on s1 "${SPIKE[@]}"
run always-on b
run lag s1 "${SPIKE[@]}"
run lead s1 "${SPIKE[@]}"
run lag b
run lead b

say "results"
"$PY" scripts/e6_run.py report --tag s1 || true
"$PY" scripts/e6_run.py report --tag b || true
"$PY" scripts/e6_run.py report --tag a || true
finish
