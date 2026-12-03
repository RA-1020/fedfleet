# KEDA: scale a site's SuperNode to zero (task 8.2)

A site with `autoscale: true` in the chart gets a KEDA ScaledObject that keeps its SuperNode
between 0 and 1 replica from a demand signal. The signal is a JSON document `{"wanted": N}`, read by
KEDA's `metrics-api` trigger:

- `wanted` >= 1: the site comes up (or stays up);
- `wanted` 0: the site goes to zero `keda.cooldownPeriod` seconds (120) after the last demand.

The Deployment of such a site has no `replicas:` field, so `helm upgrade` never fights KEDA.
Everything is off by default (`keda.enabled: false`), and `templates/scaledobject.yaml` renders only
when the cluster serves `keda.sh/v1alpha1`, so the chart still installs on a cluster without KEDA.

| File | What |
|---|---|
| `demand-stub.yaml` | k3d only: the demand signal from a ConfigMap, served by `python -m http.server` in the FedFleet image (restricted). |
| `values-k3d.yaml` | Chart values for the k3d test: KEDA on, the stub's URL, site 2 `autoscale: true`. Also linted and rendered in CI. |
| `rbac-member.yaml` | Real cluster: lets the team member manage ScaledObjects in `fedfleet` (see below). |

## Install KEDA (pinned)

```bash
helm repo add kedacore https://kedacore.github.io/charts && helm repo update kedacore
helm install keda kedacore/keda --version 2.21.1 -n keda --create-namespace --wait --timeout 10m
# Real cluster: add --set nodeSelector."fedfleet\.io/role"=control, so KEDA stays on the aggregator
# and keeps working while the Azure node is off (k3d has no such label: leave it out there).
kubectl api-resources | grep scaledobjects     # keda.sh/v1alpha1
```

2.21.1 was the newest release on 2 Dec 2026 (no breaking changes; 2.21.0's three breaking changes
concern service-account-token audiences, Temporal and Azure Pipelines, not an unauthenticated
`metrics-api` trigger). Its release notes say its dependencies keep Kubernetes 1.36; it ran without
problems on k3s v1.37.2. On k3d the first install took 8 to 9 minutes (image downloads); the operator
restarted once while starting, then stayed up.

## Try it on k3d

```bash
kubectl -n fedfleet-test apply -f deploy/k8s/keda/demand-stub.yaml
helm upgrade fft deploy/helm/fedfleet -n fedfleet-test --reset-values -f deploy/k8s/keda/values-k3d.yaml --wait
kubectl -n fedfleet-test patch configmap demand --type merge -p '{"data":{"demand.json":"{\"wanted\": 0}"}}'
kubectl -n fedfleet-test get scaledobject,hpa,pods -l fedfleet.io/site=site2 -w
# back to normal:
helm upgrade fft deploy/helm/fedfleet -n fedfleet-test --reset-values --wait
kubectl -n fedfleet-test delete -f deploy/k8s/keda/demand-stub.yaml
```

A ConfigMap edit reaches the mounted file only at the kubelet's next sync: on k3d 11 to 76 s. Time
KEDA from when the stub serves the new value, not from the edit.

## What was measured (k3d, 2 Dec 2026)

Seconds after the stub served the new value; pollingInterval 10, cooldownPeriod 120.

| | Down 1 | Down 2 | Down 3 | Up 1 | Up 2 | Up 3 |
|---|---|---|---|---|---|---|
| pod gone / pod Ready | 123 | 119 | 123 | 2 | 2 | 5 |
| SuperLink shows 2 / 3 sites online | 125 | 122 | 125 | 10 | 10 | 8 |

- Down is the cooldown plus up to one poll; up is fast because the image is already on the node.
- A run submitted while site 2 was at zero, with `min-nodes=3`, neither failed nor trained: it
  waited in `running`. When demand came back, the same run trained 3 rounds with 3 of 3 replies and
  finished `completed` (0.2030 / 0.2485 / 0.2636). Scale-to-zero delays a run, it does not break it.
  How long such a run would wait without demand was not tested (watched for 3 and 6 minutes).
- A run after scale-up: 3 of 3 replies, 0.2030 / 0.2485 / 0.2636, as without KEDA.

## On the real cluster (Rohaan)

1. Install KEDA as above (cluster admin).
2. `sudo k3s kubectl apply -f deploy/k8s/keda/rbac-member.yaml`. The KEDA chart leaves
   `rbac.aggregateToDefaultRoles` at `false`, so the built-in `admin` role in `access-member.yaml` has
   no `keda.sh` rights. Checked on k3d with the same two files:
   `kubectl auth can-i create scaledobjects.keda.sh -n fedfleet --as=system:serviceaccount:fedfleet:hashim`
   is `no` without `rbac-member.yaml` (while `create deployments` is `yes`) and `yes` with it. The
   alternative, `--set rbac.aggregateToDefaultRoles=true`, grants `keda.sh` in every namespace.
3. The demand URL is the exporter on the aggregator, `http://100.69.230.89:9101/demand.json`
   (Rohaan, 2 Dec). Site 2's pod runs on the Azure VM, which the elasticity controller starts for
   queued work and deallocates when idle, so the pod is wanted exactly while that VM is running or
   starting: `{"wanted": 1}`, else `0`. The controller decides about the machine and KEDA follows
   it with the pod; they never pull against each other. If the controller's state is missing or
   more than 120 s old the exporter answers 503 and KEDA leaves the replica count as it is. The
   host firewall admits port 9101 from the pod network only (`deploy/perimeter/`).
4. `values-real.yaml` sets `keda.enabled: true`, that URL and `autoscale: true` on site 2.

Turning it off: drop `autoscale` (or `keda.enabled`) and `helm upgrade`; the ScaledObject is removed and
the Deployment gets `replicas: 1` back (checked on k3d).

## On the real cluster (2 Dec 2026)

KEDA 2.21.1 was installed on the aggregator node (`--set nodeSelector."fedfleet\.io/role"=control`,
so KEDA never lands on the Azure node, which is off most of the time) in about a minute, the
operator restarting once while starting, as on k3d. `rbac-member.yaml` was applied (`can-i create
scaledobjects.keda.sh -n fedfleet` as hashim: yes) and the chart upgraded to revision 5 with
`values-real.yaml`. The preview diff against revision 4 held only the ScaledObject and the removal
of `replicas: 1` from site 2's Deployment. With the VM deallocated, KEDA set site 2 to 0 at once
(never active, so no cooldown). The demand URL was first fetched from a throw-away pod, through
the new host firewall rule (9101 from 10.42.0.0/16).

One cycle with the Azure VM, sampled every 5 s on the aggregator (UTC):

| Step | Time | Since the change in demand |
|---|---|---|
| VM running (`scripts/cloud_up.sh`): `/demand.json` says `wanted: 1` | 16:42:59 | 0 s |
| KEDA sets site 2 to 1 replica | 16:43:10 | 11 s |
| Pod `Pending` while the Azure node boots and rejoins | to 16:43:58 | |
| Data check (init container), then pod Running and Ready | 16:44:09 | 70 s |
| VM deallocated (`scripts/cloud_down.sh`): `wanted: 0` | 16:46:06 | 0 s |
| KEDA scales site 2 to 0 (cooldown 120 s from the last active poll) | 16:47:58 | 112 s |

- Scale-up is dominated by the node coming back (about 55 s); KEDA's own share is one poll.
- The pod left on a node that has gone stays `Terminating` until the node returns (the kubelet must
  confirm the stop); it is removed by itself at the next VM start, as at 16:44:09 above. It holds
  no replica: the Deployment is at 0.
- Not yet tested on the real cluster: KEDA's behaviour when `/demand.json` answers 503 (controller
  state missing or stale). The intended behaviour is that KEDA keeps the current replica count
  while its scaler fails and no `fallback` is set; this is our reading of KEDA, not yet observed.
