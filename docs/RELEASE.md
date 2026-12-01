# Release checklist (task 15.5)

FedFleet has no version numbers: a release is a merge to main followed by a deployment of the
changed parts to the live system. This checklist is what "deployed" means. Work through it in
order and stop at the first failure.

## 1. Before merging

- [ ] The pull request touches one task, and its description says what changed, how it was tested
      and what was not tested.
- [ ] All required checks are green: python, gateway, shell, federation, secrets, helm (and kind
      once it is required).
- [ ] No secrets in the diff: no SAS URL, function key, tunnel token, API token, origin key,
      Telegram token, service-principal file, Tailscale key, k3s token or kubeconfig token, and no
      file from certificates/ or keys/. The secrets job checks known patterns, not everything.
- [ ] If the change touches the tailnet policy: the WHOLE file is pasted, the policy's tests pass on
      save, and the owner still reaches everything.
- [ ] If it touches a service unit, the control API, the controller or the exporter: a rollback
      step is written in the pull request.

## 2. Before deploying

- [ ] No run is active: `ssh ubuntu@fedfleet-agg '~/fedfleet/.venv/bin/flwr ls fedfleet-vm'`
      shows nothing running, and the elastic queue is empty.
- [ ] The off-site backup is current: the newest state snapshot in Blob storage is under 10 minutes
      old (the FedFleetStateSnapshotStale alert is not firing).
- [ ] Note the current main commit on the aggregator (`git -C ~/fedfleet log -1 --oneline`):
      that is the rollback point.

## 3. Deploying, by what changed

| Changed | Deploy step |
| --- | --- |
| fedfleet/ (the ServerApp and ClientApp) | `git pull` in ~/fedfleet on the aggregator and on the Azure site; restart the Mac sites with `scripts/run_sites.sh fedfleet-agg 2 3`. The SuperLink itself needs no restart: each run starts a new ServerApp. |
| deploy/control_api/ | `git pull`, then `sudo systemctl restart fedfleet-control-api`; the restart is nondisruptive (13.6, D2 section 9) |
| deploy/elastic/, deploy/monitoring/, deploy/backup/, deploy/watchdog/ | `git pull`, restart only the matching unit, check `systemctl status` |
| deploy/gateway/ | `npx wrangler deploy` from deploy/gateway |
| deploy/azure_function/ | `sh deploy/azure_function/build_zip.sh`, then `az functionapp deployment source config-zip --src /tmp/fedfleet-report.zip --name fedfleet-report-429 --resource-group fedfleet-rg --build-remote true` (if it fails with connection resets on the Mac, turn IPv6 off for the deploy and restart Tailscale afterwards) |
| deploy/helm/ or the image | pin the new image tag in values-real.yaml, then `helm upgrade --install fedfleet deploy/helm/fedfleet -n fedfleet --reset-values -f deploy/helm/fedfleet/values-real.yaml` |
| deploy/tailscale/policy.hujson | paste the whole file in the admin console (section 1) |

Never stop or edit fedfleet-superlink, ~/fedfleet-state or ports 8000/9092 as part of a release.

## 4. Smoke test (after every deployment)

- [ ] `scripts/cloud_up.sh` passes its reachability checks (8000 and 9092 reachable, 3 sites online).
- [ ] Through the gateway: `GET /status` answers 200 with the expected site count.
- [ ] A 2-round run through the gateway completes with 3 of 3 replies and accuracies 0.48025 and
      0.4915 (the fixed-seed values of every 3-site run since 19 Nov).
- [ ] Grafana shows the run's rounds, and no alert is firing.
- [ ] For a chart change: `helm test fedfleet -n fedfleet`, then a hybrid run with the submit Job.
- [ ] `scripts/cloud_down.sh`.

## 5. Rollback

- Code on the aggregator: `git -C ~/fedfleet checkout <rollback commit>`, restart the same unit,
  repeat the smoke test, then revert the merge on GitHub in a pull request.
- Chart: `helm rollback fedfleet <previous revision> -n fedfleet`.
- Tailnet policy: paste the previous file (or the allow-all grant in an emergency).
- Write what happened in the project notes: what failed, when, and what was rolled back.
