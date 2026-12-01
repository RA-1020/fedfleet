#!/usr/bin/env bash
# Issue board (task 0.5): one GitHub issue per open task of Layers 1 to 3 and the deliverables,
# labelled by layer and owner, all on one GitHub Project board. Safe to run again: labels,
# the board and issues that already exist (same title) are left alone.
#
#   gh auth refresh -s project        (once: lets gh create and edit Projects)
#   scripts/seed_issue_board.sh       show what would be created (no change)
#   scripts/seed_issue_board.sh --apply
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
REPO="${REPO:-RA-1020/fedfleet}"
OWNER="${REPO%%/*}"
BOARD="FedFleet board"
APPLY=0; [ "${1:-}" = "--apply" ] && APPLY=1

# title|layer|owner|body (the state of 1 Dec 2026, from the pending-work report)
TASKS=$(cat <<'EOF'
0.1 Repository layout: decide on the planned monorepo folders|1|rohaan|Exists: fedfleet/, deploy/, scripts/, tests/. Missing: the planned folders (charts, operator, web), or a recorded decision not to add them.
0.3 Accounts: budget alerts at 25, 50 and 75%|1|rohaan|Confirm the Azure for Students budget alerts at 25/50/75% and the Oracle $1 budget alert.
2.1 Oracle VM in OpenTofu|1|rohaan|The VM, network and firewall were made by hand. Write the OpenTofu module; starts the chain to 2.8, 2.9 and 13.4.
2.2 Azure burst VM template joining k3s|1|rohaan|A template that creates a new Azure VM and joins it to k3s (today join-agent.sh by hand). Reuses 2.1's tooling.
2.5 WireGuard fallback test|1|rohaan|Show the cluster and the federation work if Tailscale is down.
2.7 cert-manager and SOPS|1|rohaan|Certificates issued in the cluster; secrets encrypted in git. TLS is done by hand with our own CA today.
2.8 MinIO and k3s snapshots|1|rohaan|k3s etcd snapshots and an object store; the Blob copy of the state database covers the aggregator today.
2.9 Rebuild-from-scratch drill|1|rohaan|Rebuild the platform from code and backups, timed. Needs 2.1 and 2.8.
10.8 Tagging standard and budgets|1|rohaan|docs/TAGGING.md; apply with scripts/apply_tags.sh (Azure) and by hand in the Oracle console.
11.1 Control API: tenants, sign-in, custom resources|1|rohaan|The minimal API is live. The rest is Layer 4 scope (7.6, 11.2, 6.x); keep as designed work unless Layer 4 starts.
12.2 Signed report on a round-completed trigger|1|rohaan|Today: on-demand JSON and HTML report. Missing: signed JSON and PDF, event-triggered.
12.3 Serverless measurement|1|rohaan|Cold start, latency and cost of the report function itself: scripts/func_latency.sh.
14.1 Experiment harness: run manifest and results store|1|rohaan|Drivers exist (e6_run.py, e9_compression.py, chaos.sh, chaos_k8s.sh); add a manifest per run and one results store.
14.7 Analysis and plots|1|rohaan|Plots for E6 (steady and spike) and the chaos drills, for D2 and D4.
15.2 Integration suite on kind in CI|1|hashim|Work plan task 1: the chart on kind, restricted Pod Security, 2-round federation.
15.5 Release checklist|1|rohaan|docs/RELEASE.md.
15.6 Patch automation: first Renovate pull request|1|rohaan|Renovate is configured and installed; merge its first update pull request.
4.7 Pod design|2|hashim|Work plan task 3: anti-affinity, data check, image pre-pull, ClientApp sidecar (optional).
8.2 KEDA scaling, scale to zero|2|hashim|Work plan task 4 on k3d; then Rohaan installs KEDA on the real cluster and wires the demand signal.
8.4 Load generator|2|rohaan|Many simulated clients and run requests. Unblocks 14.3 and 15.3.
10.6 Extended metering|2|rohaan|Metering beyond VM time: storage, egress, function calls.
13.3 Upgrade drill (Flower and k3s)|2|hashim|Work plan task 5: runbook on k3d; Rohaan runs it when a newer k3s is on the stable channel.
13.7 Scripted teardown: cluster objects|2|rohaan|Teardown of the cluster objects; a timed run.
14.3 Scaling runs, 10 to 100 clients|2|rohaan|Needs 8.4.
15.3 Load tests (k6, 100 clients)|2|rohaan|k6 against the gateway and control API. Needs 8.4.
7.2 Central DP: remaining modes|3|rohaan|DP with an epsilon meter and budget halt is done; the remaining modes in the plan, or record them as designed.
7.10 Residency labels and admission policies|3|hashim|Work plan task 2 on k3d; Rohaan applies the policy on the real cluster.
13.4 Migration drill off Oracle|3|rohaan|Cold standby on Azure exists (2.10a). Missing: moving the whole platform. 2.1 and 2.9 make it repeatable.
Demo videos for Layers 1 to 3|0|rohaan|Partition drill (L1), compression through the gateway (L2), DP kill drill (L3). The plan's shipping condition.
D3 demo and viva|0|rohaan|Demo script, rehearsals, fallback video, question bank.
D4 final report|0|rohaan|After the engineering tasks.
Portfolio (19.1 to 19.3)|0|rohaan|After D2 and D3.
EOF
)

run() { if [ "$APPLY" -eq 1 ]; then "$@"; else echo "   would run: $*"; fi; }

echo "== labels"
for l in layer-1 layer-2 layer-3 deliverable owner:rohaan owner:hashim; do
  if gh label list -R "$REPO" --limit 200 --json name --jq '.[].name' | grep -qx "$l"; then
    echo "   $l exists"
  else
    run gh label create "$l" -R "$REPO" --color 5319e7 --description "FedFleet board"
  fi
done

echo "== board"
num=$(gh project list --owner "$OWNER" --format json --jq ".projects[] | select(.title == \"$BOARD\") | .number" 2>/dev/null | head -1)
if [ -z "$num" ]; then
  if [ "$APPLY" -eq 1 ]; then
    num=$(gh project create --owner "$OWNER" --title "$BOARD" --format json --jq .number) || { echo "!! could not create the board (gh auth refresh -s project?)"; exit 1; }
    gh project link "$num" --owner "$OWNER" --repo "$REPO" || true
    echo "   created board #$num"
  else
    echo "   would create the board \"$BOARD\""
  fi
else
  echo "   board #$num exists"
fi

echo "== issues"
existing=$(gh issue list -R "$REPO" --state all --limit 500 --json title --jq '.[].title')
created=0
while IFS='|' read -r title layer owner body; do
  [ -n "$title" ] || continue
  if printf '%s\n' "$existing" | grep -qxF "$title"; then
    echo "   exists: $title"; continue
  fi
  if [ "$layer" = "0" ]; then lab="deliverable"; else lab="layer-$layer"; fi
  if [ "$APPLY" -eq 1 ]; then
    url=$(gh issue create -R "$REPO" --title "$title" --body "$body" --label "$lab" --label "owner:$owner") || { echo "!! failed: $title"; continue; }
    [ -n "$num" ] && gh project item-add "$num" --owner "$OWNER" --url "$url" >/dev/null
    echo "   created: $title"
    created=$((created + 1))
  else
    echo "   would create: [$lab, owner:$owner] $title"
  fi
done <<< "$TASKS"
[ "$APPLY" -eq 1 ] && echo "== $created issues created" || echo "(dry run; add --apply to create)"
