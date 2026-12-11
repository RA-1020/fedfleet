# FedFleet control API (WBS 11.1, v2)

A small FastAPI service on the Oracle aggregator VM, bound to `127.0.0.1:8088` only. The
public entry point is the Cloudflare Worker gateway, which checks the caller's token and rate
limit and forwards through an outbound-only tunnel, adding the origin key. No inbound port is
opened on the VM.

| Method | Path | What it does |
|---|---|---|
| GET | `/healthz` | liveness (no key) |
| GET | `/status` | state of the aggregator, exporter, backup, Prometheus and Grafana; latest run and round |
| GET | `/runs` | every run: rounds, final accuracy, resumes, dropouts, bytes, cost (list prices) |
| GET | `/runs/{name}` | one run with per-round detail |
| POST | `/runs` | start or resume a run: `{"name", "task" (from `/tasks`; default radioml-vit), "rounds" 1-20, "min_nodes" 1-3, "round_timeout" 30-900, "head_only", "compression" none/int8/topk/topk-int8, "topk_ratio" (0,1], "error_feedback", "seed" -1 or 0-1000000, "dp", "dp_mode" central/local, "dp_noise_multiplier", "dp_clip_norm", "dp_delta", "dp_max_epsilon", "secagg", "wait_for_sites", "auto_resume", "resume"}`; the field descriptions are in `RunRequest` (`app.py`) |
| POST | `/runs/{name}/stop` | stop a run started here (`flwr stop`), or take a queued one out of the queue; the checkpoint stays, so it can be resumed. The watchdog never resumes a stopped run |
| GET | `/tasks` | the task plug-ins (`fedfleet/tasks/`), read without importing PyTorch, and whether the aggregator has each task's data |
| GET | `/sites` | the sites the aggregator knows (`flwr supernode ls`: id, online or offline, since when), each named: a joined site by its join name, a built-in site as `site-<partition>` with its machine from the rate card (the newest round rows give node id → partition); the Azure site's power, minutes, budget and hourly price, and the elasticity controller's last 5 events |
| GET | `/overview` | `/status`, `/sites` and every run with its live state (queued, running, finished, stoppable) in one call: what the console polls |
| GET | `/metrics/{name}` | one run, round by round, with every value the Grafana panels plot: accuracy, sites asked/replied, bytes, round and per-site times, provider and customer cost and the running total, epsilon and sites clipped, and which round followed a resume. Read from the run's `rounds.jsonl`, the file the exporter turns into Prometheus metrics, so the console and Grafana agree |
| GET | `/alerts` | the alert rules and their state as Prometheus evaluates them (`FEDFLEET_PROMETHEUS`, default the aggregator's Tailscale address, port 9090); a firing rule lists its instances with their filled-in summaries. 503 if Prometheus cannot be reached |
| GET | `/audit` | operators only: the latest 50 changes from the audit log, newest first: when, who, what, the answer |
| GET | `/estimate` | `?task&rounds&min_nodes&head_only&compression&secagg`: median seconds, bytes and cost per round from earlier rounds of exactly that kind (DP runs excluded), times the rounds; `"basis": "none"` when there is no such round, never a guess |
| POST | `/joins` | a site asks to join: `{"site", "public_key", "residency": "apac"\|"eu", "contact"}`. The key is made on the site by `python -m fedfleet.site_cli init` (ECDSA P-384, the format Flower's site authentication uses); the private key never leaves the site |
| GET | `/joins` | join requests and their status (no keys or secrets) |
| POST | `/joins/{id}/approve` | registers the site's key with Flower (`flwr supernode register`), mints a one-time, one-hour, pre-approved Tailscale key with `tag:guest-site` and the residency tag (if the OAuth client is installed, `tailscale-oauth.conf`), and returns the **startup kit** once: aggregator address, CA certificate, that key, the deployed FedFleet commit. The kit is never stored |
| POST | `/joins/{id}/reject` | |
| POST | `/sites/{name}/remove` | unregisters a joined site's key (`flwr supernode unregister`); it can no longer connect |
| POST | `/operations/site2` | `{"action": "start"\|"stop", "confirm": "site2"}`: leaves `~/fedfleet-elastic/command.json` for the elasticity controller, the only holder of the Azure credential. It starts the VM only under the daily budget, as its own (so it is deallocated after its idle time), and never deallocates during a run or while a person holds the VM |

`POST /runs` calls `flwr run ~/fedfleet fedfleet-vm` on the VM with fixed data, backbone and
rate-card paths for the chosen task (`TASK_DATA` in `app.py`; CIFAR-10 is read from
`~/fedfleet-data/cifar-10-python.tar.gz` on every site and the aggregator, see
`scripts/fetch_dataset.py`); resuming a run under another task is refused; only the fields above can be set. Metrics go to `~/fedfleet-runs-<name>`, so
Grafana and the Blob backup pick the run up like any other. A name that already exists is
refused. The sites must already be running (`scripts/cloud_up.sh` on the Mac).

Run summaries use the same code as the Azure Function round report
(`deploy/azure_function/fedfleet_report.py`) and the rate card in `deploy/rates.toml`.

Not in this minimal version (the plan's full 11.1): tenants, Supabase sign-in, Kubernetes
custom resources. Their design, with a Federation custom resource definition that CI checks on
kind, is in `docs/design/11.1-control-api.md`.

Install steps are in the chat log of 21 Nov and the main plan doc; tests: `python tests/test_control_api.py`.

Audit: every change, and every request that was refused or failed, goes to
`~/fedfleet-audit/audit.jsonl` (backed up to Blob, never rotated). Successful reads go to
`reads.jsonl` beside it: the console polls every few seconds, so they are kept apart, rotated at
20 MB with three old files kept, and not backed up.
