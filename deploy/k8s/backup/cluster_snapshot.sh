#!/usr/bin/env bash
# Task 2.8: copy the cluster SuperLink's data out of its two volumes into a folder the Blob backup
# (which runs as ubuntu) can read. Run as root by fedfleet-cluster-snapshot.timer every 5 minutes.
#   state  /state/state.db of the cluster SuperLink -> ~ubuntu/fedfleet-cluster-backup/state/
#          as a consistent SQLite copy, with its sha256 and an integrity check
#          (deploy/backup/state_snapshot.py, the same code as for the live aggregator)
#   runs   the run folders' files that the Blob backup keeps (rounds.jsonl, checkpoints, ...)
#          -> ~ubuntu/fedfleet-cluster-backup/runs/
# k3s's own database is deliberately not copied: it is useless without the server token and the
# secrets-encryption key, which must not leave the machine (decision 0003). Changes nothing in the
# volumes; does nothing (exit 0) when the cluster or its volumes are not there.
set -uo pipefail
K="k3s kubectl"
NS="${NS:-fedfleet}"; REL="${REL:-fedfleet}"
OUT="${OUT:-/home/ubuntu/fedfleet-cluster-backup}"
REPO="${REPO:-/home/ubuntu/fedfleet}"
FILES="rounds.jsonl latest_checkpoint.pt final_exchanged.pt dp_budget.json model.onnx model_card.md"

volume_path() {  # PVC name -> host folder of its local-path volume, or nothing
  local pv
  pv=$($K -n "$NS" get pvc "$1" -o jsonpath='{.spec.volumeName}' 2>/dev/null) || return 0
  [ -n "$pv" ] && $K get pv "$pv" -o jsonpath='{.spec.hostPath.path}{.spec.local.path}' 2>/dev/null
}

command -v k3s >/dev/null || { echo "no k3s here; nothing to do"; exit 0; }
state=$(volume_path "$REL-superlink-state")
runs=$(volume_path "$REL-superlink-runs")
install -d -o ubuntu -g ubuntu -m 0755 "$OUT" "$OUT/state" "$OUT/runs"

if [ -n "$state" ] && [ -f "$state/state.db" ]; then
  python3 "$REPO/deploy/backup/state_snapshot.py" --db "$state/state.db" --out "$OUT/state"
else
  echo "cluster SuperLink state not found (volume ${state:-missing}); skipped"
fi

if [ -n "$runs" ] && [ -d "$runs" ]; then
  names=()
  for f in $FILES; do names+=(-o -name "$f"); done
  # -u copies only files newer than the copy; -p keeps their times, so the Blob backup (which
  # uploads changed files) sees unchanged files as unchanged.
  ( cd "$runs" && find . -type f \( -false "${names[@]}" \) -print0 | xargs -0 -r cp -u -p --parents -t "$OUT/runs" )
  echo "runs: $(find "$OUT/runs" -name rounds.jsonl | wc -l) run folder(s) in $OUT/runs"
else
  echo "cluster runs volume not found; skipped"
fi
chown -R ubuntu:ubuntu "$OUT"
