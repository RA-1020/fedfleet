# Rebuilding the aggregator from scratch (task 2.9)

The aggregator (the Oracle VM `fedfleet-agg`, arm64, Ubuntu 24.04) can be rebuilt on any empty
Ubuntu 24.04 machine from three sources: **this repository**, the **off-site Blob backup** and
**the operator's Mac** (the CA, the backbone and the public test set). Target (NFR5): serving
training again within 60 minutes. `scripts/rebuild_drill.sh` proves it on a throw-away Azure VM.

## What comes from where

| Part | Source | How |
| --- | --- | --- |
| Packages, Python environment (Flower 1.38.0, PyTorch CPU), control API | repository | `install.sh` |
| systemd units, Prometheus rules and settings, Grafana provisioning, host firewall, patching | repository | `install.sh`; the live address in the unit files is replaced by the new machine's |
| SuperLink state (registered site keys, runs) | Blob: `fedfleet-state-backup/` (5-minute snapshot, integrity-checked) | `~/fedfleet-state/state.db` |
| Run folders, access log, elasticity record | Blob: `fedfleet-runs*/`, `fedfleet-audit/`, `fedfleet-elastic/events.jsonl` | copied to `~` |
| Backbone, public test set | the Mac (`backbone.pt`, `data/radioml_public_test.pt`) | `~/fedfleet/` |
| SuperLink TLS certificate | **new**, signed by the CA on the Mac; its key is made for the machine and copied only to it | `~/fedfleet/certificates/` |
| Control API origin key, Grafana admin password | **new**, made on the machine by `install.sh` (decision 0002) | `/etc/fedfleet/control-api.env`, `/root/grafana-admin-password` |
| Blob SAS, report webhook, Azure service principal, Cloudflare tunnel token, k3s | **new or re-issued by hand** (below); never copied from the old machine | |

Two settings that until 2 December 2026 existed only on the live machine are now written by
`install.sh`: Prometheus's listen address (`/etc/default/prometheus`) and Grafana's
(`GF_SERVER_HTTP_ADDR` in `/etc/default/grafana-server`), both the Tailscale address only. The
elasticity controller's record (`~/fedfleet-elastic/events.jsonl`, the evidence for E6) was not
backed up before 2 December; `blob_backup.py` now includes it.

## The drill (nothing live is changed)

1. A one-off Tailscale key (Settings > Keys: Reusable off, 1 day, Ephemeral on, Pre-approved on,
   tags `tag:aggregator` and `tag:region-ap-indiasouthcentral`) in `~/.fedfleet-ts-rebuild-key`,
   mode 600.
2. `scripts/cloud_up.sh` (sites running), then `scripts/rebuild_drill.sh all rb-a`.
3. `scripts/rebuild_drill.sh back`, `scripts/rebuild_drill.sh down`, `scripts/cloud_down.sh`.

`all` creates an ARM VM (`Standard_B2ps_v2`, as the Oracle machine is arm64; an x86 `B2s` if
Azure refuses that size in site 2's region) in its own resource group, joins it to the tailnet,
downloads the whole Blob container, checks the state snapshot, makes the certificate, copies the
committed repository (`git archive HEAD`) and the restored files, and runs `install.sh` in drill
mode. It then points the three sites at the new machine, starts a 2-round run through the new
machine's own control API, checks the exporter, Prometheus and Grafana, and prints a timeline
from the start. In drill mode the Blob backup stays off (it would write into the live
container), as does the elasticity controller (it has no credentials there). The live
aggregator keeps running throughout; only the sites move, and `back` returns them.

## After a real loss of the aggregator

Do not create another Oracle A1 instance from here: Oracle's free Arm allowance is fully used and
resizing or recreating it is outside this procedure. Any Ubuntu 24.04 machine with 2 vCPU and
8 GB works; arm64 matches the original.

1. **Machine and tailnet.** Remove the lost `fedfleet-agg` from the tailnet (admin console,
   Machines). Join the new machine with a key tagged `tag:aggregator` and its region tag, as
   hostname `fedfleet-agg`, so the sites, the Mac and site 2's service find it by the same name.
   Tailscale lets an admin edit a machine's IPv4 address; giving the new machine
   `100.69.230.89` would keep every address-based setting (exporter, Prometheus, the k3s
   certificate) unchanged. (That the old address is free once the old machine is removed is our
   understanding of Tailscale, not yet tried.)
2. **Files.** From the Mac, as `rebuild_drill.sh install` does: the repository, the Blob backup,
   the backbone and public test set, and a new certificate for the machine (`certificates/`).
3. `sudo FF_MODE=real ~/fedfleet/deploy/rebuild/install.sh`.
4. **Credentials, each issued again and never copied from the old machine:**
   - Blob: a new SAS (container > Shared access tokens, Create and Write, HTTPS only) into
     `~/.fedfleet-blob-sas` (600), then `sudo systemctl enable --now fedfleet-backup`. The old
     SAS stays valid until it expires unless the storage key that signed it is rotated, which
     also ends every other SAS signed with that key (the report function's among them).
   - Report webhook: the function key from the Azure portal into `~/.fedfleet-report-webhook` (600).
   - Gateway: `install.sh` made a new origin key; give it to the Worker from the Mac, in
     `deploy/gateway`, piped and never shown:
     `ssh ubuntu@fedfleet-agg "sudo sed -n 's/^FEDFLEET_ORIGIN_KEY=//p' /etc/fedfleet/control-api.env" | npx wrangler secret put ORIGIN_KEY`
   - Cloudflare tunnel: install `cloudflared` and run the existing tunnel with a token from the
     Cloudflare dashboard (deploy/gateway/README.md); the old connector stops counting once its
     machine is gone.
   - Elasticity controller: `deploy/elastic/README.md`, steps 2 and 3 (a new service principal
     secret, the old one deleted), then `sudo systemctl enable --now fedfleet-elastic`.
5. **Cluster** (optional, separate): `deploy/k8s/install-server.sh`, then the secrets and
   certificate scripts in `deploy/k8s/` and `deploy/k8s/certs/`; KEDA as in
   `deploy/k8s/keda/README.md`.
6. Check: `python scripts/perimeter_check.py` (firewall), the Grafana dashboard, and a 2-round run
   through the gateway.

## Drill results (3 December 2026)

Run `rb-b`, a clean `scripts/rebuild_drill.sh all` on a new VM (Azure refused the Arm size
`Standard_B2ps_v2` in India South Central, so it was an x86 `Standard_B2s`; the original is arm64):

| Step | Seconds from start |
|---|---|
| VM created | 90 |
| on the tailnet | 113 |
| Blob backup downloaded (402 files, 47 MB) and the state snapshot checked | 201 |
| certificate made, repository and restored files copied | 297 |
| `install.sh` finished, all services active | 572 |
| 3 sites online | 585 |
| 2-round run started through the new machine's control API | 595 |
| run finished, 3 of 3 replies in both rounds | 646 |

10 min 46 s against the 60-minute target. Accuracies 0.48025 and 0.4915, identical to the same
configuration on the live aggregator; round times 18.6 s. Exporter, Prometheus targets and Grafana
healthy; backup and elasticity controller off, as drill mode requires.

The first attempt (`rb-a`) found two defects, fixed before `rb-b`: Grafana's package sandbox stops
`ip` from reading network interfaces, so the wait for the Tailscale address never succeeded inside
it (the wait now runs outside the sandbox); and Prometheus's and Grafana's listen addresses were set
only on the live machine (now written by `install.sh`). Separately, the elasticity controller's
record was not in the Blob backup (added). Not exercised: the steps in "After a real loss" that
re-issue credentials and re-point the tunnel and gateway, and the k3s cluster.

## Migration drill (task 13.4, 10 December 2026)

The rebuild drill above builds a second aggregator but never lets it serve. This drill moved the live
platform to it and back: the public gateway, the Cloudflare tunnel, the Blob backup and the three
sites, with a run started on Oracle and finished on the new machine. Run step by step from the Mac
(commands in the session notes; the building steps are `rebuild_drill.sh up`, `install` and
`verify`, the rest is listed below). Times are UTC.

**Outage probe.** For the whole drill a loop on the Mac called `GET /status` through the public
gateway every 5-6 s (under the gateway's limit then, 20 requests a minute) and logged the HTTP status.

**Before.** A 3-round run `mig` through the gateway on Oracle: 3/3 replies, 0.48025 / 0.4915 /
0.497. Its checkpoint was in Blob at 11:00:35 and the state snapshot was forced, so the new machine
would be restored with round 3.

**Build** (`rebuild_drill.sh up`, `install`, `verify mig-verify`): Standard_B2ps_v2 refused again in
indiasouthcentral, so an x86 Standard_B2s, i.e. the platform also moved from arm64 to x86_64. VM
151.6 s, tailnet 163.8 s, Blob downloaded 254.1 s, files copied 346.5 s, install.sh 629.0 s, 3 sites
641.6 s, a 2-round run through the new machine's own control API done at 723.6 s (0.48025 /
0.4915, 3/3). The public gateway still served from Oracle throughout (probe 200).

**Preparation on the new machine (no outage).** `cloudflared` 2026.12.0 (amd64) from Cloudflare's
apt repository; Oracle's unit file copied (it holds no secret: `--token-file
/etc/cloudflared/token`); the tunnel token piped from Oracle's root-only file into the same path on
the new machine (240 bytes, 600 root), never shown or stored on the Mac. One Blob writer at a time:
Oracle's `fedfleet-backup` stopped, a new SAS (create and write, HTTPS only, 2 days) issued with
`az storage container generate-sas` and piped into `~/.fedfleet-blob-sas`, the report webhook piped
from Oracle, `fedfleet-backup` enabled on the new machine (uploads within 20 s, no errors).

**Cut-over:**

| UTC | Step |
|---|---|
| 12:56:04 | `cloudflared` stopped on Oracle |
| 12:56:06 | the new machine's origin key piped into `wrangler secret put ORIGIN_KEY` (Success) |
| 12:56:11 | `cloudflared` started on the new machine |
| 12:56:18 | gateway 200, answered by the new machine (its latest run `mig-verify`) |

Probe: 200 at 12:56:02, 502 at 12:56:08 and 12:56:14, 200 at 12:56:19. **Public API outage 14 s by
the step times (probe: between 6 and 17 s).**

**Run continued on the new machine.** The first resume was refused by the control API (409: one
site online, three needed): the Mac sites, moved at about 11:13 by `verify`, had stopped answering
after 1 h 40 min idle, as first seen on 19 November (Mac SuperNodes after sleep or long uptime). After
restarting them against the new machine, `POST /runs {"name":"mig","rounds":6,"resume":true}`
through the gateway resumed from the round-3 checkpoint that came from Oracle through Blob:

| Round | Machine | Replies | Accuracy | Undisturbed 6-round run |
|---|---|---|---|---|
| 1-3 | Oracle (arm64) | 3/3 | 0.48025 / 0.4915 / 0.497 | the same |
| 4-6 | new machine (x86_64) | 3/3 | 0.50875 / 0.51 / 0.511 | the same |

The run's files reached Blob from the new machine at 13:01:07.

**Failback:**

| UTC | Step |
|---|---|
| 13:02:18 | `fedfleet-runs-mig` (6 rounds) and `fedfleet-runs-mig-verify` copied new machine -> Oracle (tar over SSH) |
| 13:02:21 | Blob writer: `fedfleet-backup` off on the new machine, on at Oracle (Oracle's own SAS) |
| 13:02:24 | `cloudflared` stopped on the new machine |
| 13:02:25 | Oracle's origin key piped into the Worker (Success) |
| 13:02:29 | `cloudflared` started on Oracle |
| 13:02:35 | gateway 200 |

Probe: 200 at 13:02:23, 502 at 13:02:29, 200 at 13:02:35. **Public API outage 11 s by the step
times (probe: between 1 and 12 s).** Oracle uploaded `mig-verify` at 13:02:27-28. Then
`rebuild_drill.sh back` (sites to Oracle, site 2's drop-in removed), a 2-round run `mig-back` through
the gateway on Oracle (3/3, 0.48025 / 0.4915), `rebuild_drill.sh down` (all six resources of
`fedfleet-rebuild-rg` deleted; the ephemeral tailnet node left with the machine) and
`scripts/cloud_down.sh`.

**Lessons for a real migration**

- Restart the Mac sites against the new aggregator just before the cut-over, not when the machine
  is built: idle Mac SuperNodes stop answering, and the control API then refuses runs.
- The cut-over order (stop the old connector, set the Worker's origin key, start the new connector)
  means the gateway never reaches a control API with the wrong key; the outage is the time those
  three steps take.
- Only one machine writes to the Blob container at a time: stop the old backup before starting the
  new one.

**Deviations from "After a real loss" above, and why.** The tunnel token was copied from the old
machine instead of issued from the Cloudflare dashboard, because the old machine was there and the
dashboard asks for a payment card. Two SASs were issued for this drill (one was discarded unused when
a step failed in zsh before it was stored); both are create-and-write only and expire on 12 December
2026; the storage key was not rotated. The new machine's origin key was not kept: the Worker holds
Oracle's key again.

**Not covered:** k3s (the cluster was rebuilt from its own backups in the 2.8 drill, `deploy/k8s/REBUILD.md`)
and the elasticity controller (it would need a new service principal; it stayed off on the new
machine). The audit entries written by the new machine's control API (`~/fedfleet-audit/audit.jsonl`
there) were not merged into Oracle's log; they went with the machine.
