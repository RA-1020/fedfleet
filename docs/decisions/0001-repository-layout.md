# 0001. Repository layout (task 0.1)

Date: 2 December 2026. Status: accepted.

## Context

The plan of record (task 0.1) asked for a monorepo with top-level folders for Helm charts, a
Kubernetes operator and a web front end, beside the Python package. By 2 December the repository
holds one Python package and the deployment files of every service that runs, and two of the three
planned folders would have nothing to hold: the operator and the web front end belong to the full
control API (11.1, tenants, sign-in and custom resources), which is deferred to Layer 4 and
described in D2 as designed work.

## Decision

Keep one repository and the current layout. Each planned folder maps as follows:

| Planned folder | Where it is | Why |
| --- | --- | --- |
| `charts/` | `deploy/helm/fedfleet/` | One chart. Keeping it under `deploy/` puts it beside the other deployment files (k3s scripts, policies, Chaos Mesh, monitoring) that it is installed and tested with; CI's `helm` and `kind` jobs point at this path. |
| `operator/` | not created | No operator exists. The minimal control API (`deploy/control_api/`) and the Cloudflare gateway (`deploy/gateway/`) start and inspect runs; custom resources are Layer 4 work. |
| `web/` | not created | No web front end exists. Grafana (`deploy/monitoring/`) and the report function (`deploy/azure_function/`) are the views; a tenant-facing front end is Layer 4 work. |

Empty folders are not created: git does not track them, and a folder with only a placeholder
would suggest work that does not exist. If Layer 4 is built, `operator/` and `web/` are added at
the top level then, beside `fedfleet/`, each with its own README and CI job.

## The layout

```
fedfleet/        the Python package: model, data, training, server and client apps, cost model
tests/           unit and integration tests (pytest), run in CI on every pull request
scripts/         operator scripts: cloud up and down, runs, drills, experiments, reports, checks
deploy/          everything that runs somewhere, one folder per service or platform:
  helm/fedfleet/   the Helm chart (aggregator, sites, network policy, pre-pull)
  k8s/             k3s install and join, cluster access, residency policy, Chaos Mesh, Jobs
  azure_function/  round report and signed reports;  gateway/  Cloudflare Worker
  control_api/     minimal control API;  elastic/  elasticity controller;  watchdog/  recovery
  backup/          Blob backup;  standby/  cold standby;  monitoring/  Prometheus and Grafana
  tailscale/  perimeter/  tls/  oracle/  site/  local/  loadtest/   network, hosts, load tests
  rates.toml       the rate card used by the cost model
results/         experiment results with manifests, and the figures drawn from them
experiments/     one-off technical spikes (the SecAgg+ spike of 24 November)
docs/            release checklist, tagging standard, decision records
logs/            local run output (ignored by git)
```

## Consequences

- Paths used by CI, the README and D2 stay valid; nothing moves.
- A reader looking for the planned `charts/` folder finds this record, which points to
  `deploy/helm/fedfleet/`.
- Task 0.1 is closed by this decision rather than by new folders.
