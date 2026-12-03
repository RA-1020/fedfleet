# Rebuilding the k3s cluster (task 2.8, decision 0003)

The cluster is rebuilt from this repository in the order below; only its two data volumes come
from the Blob backup. Run on the aggregator as ubuntu unless a step says the Mac. `K` is
`sudo k3s kubectl`; `H` is `sudo KUBECONFIG=/etc/rancher/k3s/k3s.yaml helm`.

| # | Step | Where | Recreates |
|---|---|---|---|
| 1 | `CONFIRM=yes deploy/k8s/install-server.sh` | aggregator | k3s v1.37.2 (pinned), node labels role, cloud, region; secrets encryption |
| 2 | `deploy/k8s/join-agent.sh` (README in that file) | Azure site (VM running) | the agent and its labels cloud, site, residency |
| 3 | `K apply -f deploy/k8s/access-member.yaml`, then `deploy/k8s/access-kubeconfig.sh` | aggregator | namespace `fedfleet` with Pod Security restricted; the team member's access |
| 4 | `K apply -f deploy/k8s/policies/residency.yaml`; `K label namespace fedfleet fedfleet.io/residency-enforced=true` | aggregator | the residency policy, enforced |
| 5 | `K apply -f deploy/k8s/site2-data.yaml` (site 2's data must be on the Azure VM, PHASE4.md step 1) | aggregator | site 2's data volume |
| 6 | `deploy/k8s/phase4-secrets.sh` | Mac | `superlink-tls`, `fedfleet-ca`, `site-2-auth` |
| 7 | cert-manager v1.21.3, then `deploy/k8s/certs/intermediate.sh request`, `sign` (Mac), `install` | both | cert-manager and the intermediate CA (`deploy/k8s/certs/README.md`) |
| 8 | KEDA 2.21.1 with `--set nodeSelector."fedfleet\.io/role"=control`, then `K apply -f deploy/k8s/keda/rbac-member.yaml` | aggregator | KEDA and the team member's ScaledObject rights (`deploy/k8s/keda/README.md`) |
| 9 | `H upgrade --install fedfleet deploy/helm/fedfleet -n fedfleet --reset-values -f deploy/helm/fedfleet/values-real.yaml` | aggregator | FedFleet (SuperLink, site 2, certificate, ScaledObject, NetworkPolicy, volumes) |
| 10 | Restore the volumes (below) | aggregator | the cluster SuperLink's state and runs |
| 11 | Optional: Chaos Mesh 2.8.8 (`deploy/k8s/chaos/README.md`) | aggregator | the chaos drills |
| 12 | `deploy/k8s/phase4-register.sh` (Mac), then a run (PHASE4.md steps 6-8) | Mac | proof: a hybrid run |

## Restoring the two volumes (step 10)

The chart creates empty volumes; the SuperLink must not run while they are filled.

```
K -n fedfleet scale deploy fedfleet-superlink --replicas=0
az storage blob download-batch --account-name fedfleetruns429 --source fedfleet-runs \
  --pattern 'fedfleet-cluster-backup/*' --destination ~/restore --auth-mode key      # on the Mac, then copy over
for c in state runs; do
  pv=$(K -n fedfleet get pvc fedfleet-superlink-$c -o jsonpath='{.spec.volumeName}')
  echo "$c -> $(K get pv "$pv" -o jsonpath='{.spec.hostPath.path}{.spec.local.path}')"
done
# state: check state_snapshot.json's sha256 against state.db, then copy state.db into the state
#        volume's folder; runs: copy the fedfleet-runs-* folders into the runs volume's folder.
sudo chown -R 10001:10001 <state folder> <runs folder>
K -n fedfleet scale deploy fedfleet-superlink --replicas=1
```

## Not restored, on purpose

k3s's own database, token and encryption key (decision 0003): the rebuilt cluster has new ones.
Helm history starts again at revision 1.
