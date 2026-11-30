# Phase 4: FedFleet on the real cluster (hybrid federation)

Beside the live federation, never instead of it (no switch-over before the course ends).

```
Mac (outside the cluster)                  k3s cluster (namespace fedfleet, Pod Security restricted)
  site 0, site 1  --Tailscale, NodePort 30092-->  Oracle node: SuperLink + ServerApp (TLS, site auth)
                                                    ^ pod network (flannel over Tailscale)
                                                  Azure node: site 2 pod, data read-only (local PV)
```

Order (Rohaan runs; each step checked before the next):
1. Azure VM: copy site 2's data, cache and backbone to /srv/fedfleet-site2 (root:10001, 750/640).
2. `sudo k3s kubectl apply -f deploy/k8s/site2-data.yaml` (StorageClass, PV, PVC; admin).
3. `deploy/k8s/phase4-secrets.sh` from the Mac (superlink-tls, fedfleet-ca, site-2-auth).
4. Render check, then `helm upgrade --install fedfleet deploy/helm/fedfleet -n fedfleet --reset-values -f deploy/helm/fedfleet/values-real.yaml`.
5. `deploy/k8s/phase4-register.sh` from the Mac (site public keys; ServerApp files on the run volume).
6. Mac sites to the cluster: `scripts/stop_local.sh; FEDFLEET_SITE_PORT=30092 scripts/run_sites.sh fedfleet-agg 2 3`.
7. Run: `sed "s/@RUN_NAME@/k8s-hybrid-a/; s/@ROUNDS@/3/; s/@RESUME@/false/" deploy/k8s/submit-job-real.yaml | sudo k3s kubectl apply -f -`,
   compare with the same run on the live federation (k3s-joined, 30 Nov: 0.48025 / 0.4915 / 0.497).
8. Back: Mac sites to the live aggregator (`scripts/run_sites.sh fedfleet-agg 2 3`), `scripts/cloud_down.sh`.

Only one site 2 trains at a time: the live site 2 service stays connected to the live SuperLink but
idle while the cluster runs, and runs go to one federation or the other, never both.

## First hybrid run (30 Nov 2026, k8s-hybrid-a, 3 rounds) - VERIFIED

| Round | Live federation (k3s-joined) | Hybrid on Kubernetes | Round time live / k8s |
|---|---|---|---|
| 1 | 0.48025 | 0.48025 | 33.9 / 30.7 s |
| 2 | 0.4915 | 0.4915 | 18.7 / 19.7 s |
| 3 | 0.497 | 0.497 | 19.4 / 18.7 s |

3/3 replies every round. Image sha-3246273 (app code identical to main). Pods after the run:
SuperLink 39m CPU / 202 MiB, site 2 8m / 273 MiB (idle figures, not the training peak).
Notes: read run folders through the pod (`kubectl exec deploy/fedfleet-superlink -- cat ...`),
the volume folder is root-only; after registering keys, restart a crash-looping site pod
(`kubectl delete pod -l fedfleet.io/site=site2`) instead of waiting for its back-off.
