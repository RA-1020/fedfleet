# Rebuilding the k3s cluster (task 2.8, decision 0003)

The cluster is rebuilt from this repository in the order below; only its two data volumes come
from the Blob backup. Run on the aggregator as ubuntu unless a step says the Mac. `K` is
`sudo k3s kubectl`; `H` is `sudo KUBECONFIG=/etc/rancher/k3s/k3s.yaml helm`. Copy the repository to
the aggregator with tracked files only (`git ls-files -z | rsync -a --from0 --files-from=- ./
ubuntu@fedfleet-agg:~/fedfleet/`, in `~/fedfleet` on the Mac). On the Mac, activate the project's
environment first (`source .venv/bin/activate`), or the Mac sites cannot start.

| # | Step | Where | Recreates |
|---|---|---|---|
| 0 | `sudo systemctl disable --now fedfleet-cluster-snapshot.timer`; download the Blob copy (below) and check its sha256 | aggregator, Mac | a frozen restore source |
| 1 | `CONFIRM=yes deploy/k8s/install-server.sh` | aggregator | k3s v1.37.2 (pinned), node labels role, cloud, region; secrets encryption |
| 2 | bootstrap token by pipe (below), then `ssh ubuntu@fedfleet-site2 'CONFIRM=yes bash -s 100.69.230.89' < deploy/k8s/join-agent.sh` | Mac | the agent and its labels cloud, site, residency |
| 3 | `K apply -f deploy/k8s/access-member.yaml`, then `deploy/k8s/access-kubeconfig.sh` | aggregator | namespace `fedfleet` with Pod Security restricted; the team member's access (new 30-day kubeconfig) |
| 4 | `K apply -f deploy/k8s/policies/residency.yaml`; `K label namespace fedfleet fedfleet.io/residency-enforced=true` | aggregator | the residency policy, enforced |
| 5 | `K apply -f deploy/k8s/site2-data.yaml` (site 2's data must be on the Azure VM, PHASE4.md step 1) | aggregator | site 2's data volume |
| 6 | `deploy/k8s/phase4-secrets.sh` | Mac | `superlink-tls`, `fedfleet-ca`, `site-2-auth` |
| 7 | `H repo add jetstack https://charts.jetstack.io`, cert-manager v1.21.3, then `deploy/k8s/certs/intermediate.sh request`, `sign` (Mac), `install` | both | cert-manager and the intermediate CA (`deploy/k8s/certs/README.md`) |
| 8 | `H repo add kedacore https://kedacore.github.io/charts`, KEDA 2.21.1 with `--set nodeSelector."fedfleet\.io/role"=control`, then `K apply -f deploy/k8s/keda/rbac-member.yaml` | aggregator | KEDA and the team member's ScaledObject rights (`deploy/k8s/keda/README.md`) |
| 9 | `H upgrade --install fedfleet deploy/helm/fedfleet -n fedfleet --reset-values -f deploy/helm/fedfleet/values-real.yaml --wait --timeout 10m` | aggregator | FedFleet (SuperLink, site 2, certificate, ScaledObject, NetworkPolicy, volumes) |
| 10 | Restore the volumes (below) | aggregator | the cluster SuperLink's state and runs |
| 11 | Chaos Mesh 2.8.8 (`deploy/k8s/chaos/README.md`, includes its `repo add`) | aggregator | the chaos drills |
| 12 | `deploy/k8s/phase4-register.sh` (Mac; required: it also puts backbone, public test set and rate card on the runs volume, which the backup does not hold), then a run (PHASE4.md steps 6-8) | Mac | proof: a hybrid run |
| 13 | `sudo systemctl enable --now fedfleet-cluster-snapshot.timer` | aggregator | the 5-minute copy of the volumes |

Helm keeps its chart repositories per user, so a repository added without `sudo` is not visible to
`H`; add each one as in steps 7, 8 and 11 (a repository that is already there is harmless).

## Join token (step 2)

Agents join with a bootstrap token: it can only join agents and expires (decision 0003). It goes
from the aggregator into the Azure VM by pipe and is never on screen:

```
ssh ubuntu@fedfleet-agg 'sudo k3s token create --ttl 20m --description site2-join' \
  | ssh ubuntu@fedfleet-site2 'sudo sh -c "umask 077; cat > /root/k3s-token"; sudo wc -c /root/k3s-token'
```

Leave `/root/k3s-token` in place after the join. Measured in the drill: once joined, the agent
restarts with the token expired (Ready within 30 s), but without the file it does not start
("Waiting for file \"/root/k3s-token\" to be created"). An expired bootstrap token is the safest
thing that file can hold.

## Restore source (step 0)

The snapshot timer must be off for the whole rebuild: from step 9 the new SuperLink writes a fresh
database into the empty volume, and the next snapshot would otherwise upload it over the good Blob
copy. (`deploy/backup/state_snapshot.py` now also refuses a copy with fewer runs than the snapshot
it replaces; the timer stays off anyway.) On the Mac:

```
az storage blob download-batch --account-name fedfleetruns429 --source fedfleet-runs \
  --pattern 'fedfleet-cluster-backup/*' --destination ~/fedfleet-restore --auth-mode key -o none
shasum -a 256 ~/fedfleet-restore/fedfleet-cluster-backup/state/state.db    # = sha256 in state_snapshot.json
rsync -a ~/fedfleet-restore/fedfleet-cluster-backup/ ubuntu@fedfleet-agg:restore/
```

## Restoring the two volumes (step 10)

The chart creates the volumes and the SuperLink starts on an empty database; it must not run while
they are filled. The fresh database may have left SQLite side files (`state.db-wal`, `state.db-shm`)
that SQLite would apply to the restored file, so they are deleted first.

```
K -n fedfleet scale deploy fedfleet-superlink --replicas=0      # wait until its pod is gone
vol() { pv=$(K -n fedfleet get pvc "fedfleet-superlink-$1" -o jsonpath='{.spec.volumeName}'); \
        K get pv "$pv" -o jsonpath='{.spec.hostPath.path}{.spec.local.path}'; }
S=$(vol state); R=$(vol runs)
sha256sum ~/restore/state/state.db                                # = sha256 in state_snapshot.json
sudo rm -f "$S/state.db" "$S/state.db-wal" "$S/state.db-shm" "$S/state.db-journal"
sudo cp ~/restore/state/state.db "$S/state.db"
sudo cp -a ~/restore/runs/. "$R/"
sudo chown -R 10001:10001 "$S" "$R"
sudo python3 -c "import sqlite3,sys;print(sqlite3.connect(sys.argv[1]).execute('pragma integrity_check').fetchone()[0])" "$S/state.db"
K -n fedfleet scale deploy fedfleet-superlink --replicas=1
rm -rf ~/restore
```

The restored database keeps the sites' registrations, so step 12 reports "Public key already in
use" for all three sites; that is expected.

## Not restored, on purpose

k3s's own database, token and encryption key (decision 0003): the rebuilt cluster has new ones.
Helm history starts again at revision 1.

## Recovery drill (7 December 2026) - VERIFIED

Both nodes' k3s removed (`k3s-agent-uninstall.sh` on site 2, `k3s-uninstall.sh` on the aggregator,
each as a transient systemd unit so an SSH drop cannot stop it), then the steps above. The live
federation (systemd) kept running throughout: all five services active, ports 9092, 8088 and 9101
listening; the uninstall removed only k3s's firewall rules (532 to 70 lines) and kept ours.

| Moment (UTC) | Time | Since loss |
|---|---|---|
| Cluster lost (both uninstalls done) | 13:37:56 | 0 |
| Both nodes Ready (steps 1-2: 29 s and 25 s) | 13:40:16 | 2 min 20 s |
| Steps 3-8 done (cert-manager 30 s, KEDA 82 s, secrets 7 s, intermediate 3 s) | 13:44:36 | 6 min 40 s |
| Chart deployed, certificate Ready, KEDA active (step 9: 2 min 19 s) | 13:48:14 | 10 min 18 s |
| Volumes restored and checked (step 10: 19 s) | 13:48:53 | 10 min 57 s |
| Run started, waiting for the Mac sites | 13:51:04 | 13 min 8 s |
| First round complete | 13:56:44 | 18 min 48 s |

- The commands themselves took about 6 minutes; the rest was operator time, one retried step
  (KEDA, below) and 5 minutes in which the Mac sites were not running (below). Without that, the
  first round would have completed at about 13:52, about 14 minutes after the loss (estimated from
  the run's start and a normal first round, not measured).
- Restore: the Blob copy (17 files) matched its recorded sha256 `8cf6335191e8...`; the restored
  database passed `integrity_check` and kept that hash; all 5 run folders came back. The sites'
  registrations survived: all three were "already in use", and the sites came back under their
  30 November node IDs.
- Proof run `drill28-a` (3 rounds, 3/3 replies each round): 0.48025 / 0.4915 / 0.497, identical
  to the first hybrid run (30 November, PHASE4.md) and to the live federation. Round times 27.8,
  19.8 and 21.7 s.
- Release values identical to before except the pause image, pinned to a digest by #100 that day.

Found by the drill, and fixed in this runbook and the scripts:

1. The snapshot timer would have overwritten the good backup with the fresh 348 KB database before
   step 10 (the database was there; the timer had been stopped beforehand). Step 0 and the
   fewer-runs guard in `state_snapshot.py`.
2. The join token. The runbook did not say how it reaches the VM, and the first join most likely
   used the server token (inferred). Now a 20-minute bootstrap token by pipe (step 2, decision 0003).
3. Helm's `kedacore` repository was missing for root (added without `sudo` on 2 December); KEDA
   failed once. Every step now adds its repository.
4. SQLite side files of the fresh database: now deleted before the restored file is copied in.
5. Step 12 is required, not optional: the ServerApp's files are not in the backup.
6. `scripts/run_sites.sh` reported "started" when Flower was not on the PATH (a new terminal without
   the project's environment); it now stops with a message. `scripts/cloud_up.sh` stops too.
7. The exclude list used to copy the repository did not cover `deploy/tofu/oracle/` and had put
   local OpenTofu state (`terraform.tfstate`, `ids.auto.tfvars`, provider cache) on the aggregator on
   3 December. Removed; copies now take tracked files only.
