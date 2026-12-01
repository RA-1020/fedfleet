# Tagging standard (task 10.8)

One set of keys on every provider that supports tags, so cost and ownership can be read the same
way everywhere. Keys and values are lower case, letters, digits and hyphens.

| Key | Values | Meaning |
| --- | --- | --- |
| project | fedfleet | Always present |
| component | aggregator, site, standby, backup, report, gateway, network, storage, cluster | What the resource is for |
| env | live, test | live = serves the federation; test = experiments, drills, k3d/kind |
| owner | rohaan, hashim, saad | Who answers for it |
| cost-center | se315 | The course; lets course costs be split from anything else on the accounts |
| managed-by | manual, script, tofu, helm | How it was created, so nobody edits a scripted resource by hand |

## Where the tags go

| Provider | How | Notes |
| --- | --- | --- |
| Azure | resource tags, applied by `scripts/apply_tags.sh` to everything in fedfleet-rg | Cost Management can group by these tags |
| Oracle | free-form tags on the instance, VCN and boot volume, set in the console (Hashim's tenancy) | Same keys and values |
| Kubernetes | labels `app.kubernetes.io/part-of: fedfleet`, `fedfleet.io/component`, `fedfleet.io/env` on chart objects | Not on the chart yet (to add with the pod-design work, 4.7); existing labels stay |
| Tailscale | ACL tags (tag:aggregator, tag:site, tag:region-*, tag:residency-*) | Access control, not cost; unchanged |
| Cloudflare | no tags on Workers or tunnels; names start with `fedfleet-` | Naming is the standard here |
| GitHub | labels on issues: `layer-1` to `layer-5`, `owner:<name>` | Set by `scripts/seed_issue_board.sh` |
| Run folders and Blob names | `fedfleet-runs-<run name>` | Already the convention |

## Budgets

| Account | Budget and alerts | Where |
| --- | --- | --- |
| Azure for Students | $100 a year, alerts at 25, 50 and 75% (plan 0.3) | Cost Management > Budgets |
| Oracle (Always Free) | $1 a month, alert to the tenancy owner | Billing > Budgets (Hashim's tenancy) |
| Cloudflare, Tailscale, GitHub | free plans; no billing to watch | — |
