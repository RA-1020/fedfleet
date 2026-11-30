# Chaos Mesh on the real cluster (task 9.1)

Chaos Mesh 2.8.8, installed by the cluster admin (it adds cluster-wide resource types and a
privileged daemon on every node that can kill and disturb containers). It acts only on pods in
namespaces annotated `chaos-mesh.org/inject=enabled`, i.e. only `fedfleet`
(`enableFilterNamespace: true` in values.yaml):

    sudo KUBECONFIG=/etc/rancher/k3s/k3s.yaml helm repo add chaos-mesh https://charts.chaos-mesh.org
    sudo KUBECONFIG=/etc/rancher/k3s/k3s.yaml helm upgrade --install chaos-mesh chaos-mesh/chaos-mesh \
      -n chaos-mesh --create-namespace --version 2.8.8 -f deploy/k8s/chaos/values.yaml --wait
    sudo k3s kubectl annotate ns fedfleet chaos-mesh.org/inject=enabled --overwrite

Drills (from the Mac, hybrid federation up): `scripts/chaos_k8s.sh site <name>` kills the site 2
pod after round 2 of a 6-round run; `scripts/chaos_k8s.sh superlink <name>` kills the SuperLink pod
and resumes the run from its checkpoint. Times are measured on the aggregator from the moment the
PodChaos object is created; a site counts as back only when Flower's `online-at` for it is later
than that moment. Remove: `helm uninstall chaos-mesh -n chaos-mesh` and delete the CRDs
(`kubectl get crd -o name | grep chaos-mesh.org | xargs kubectl delete`).

## Results (30 Nov 2026, hybrid federation, 6 rounds, Chaos Mesh 2.8.8) - VERIFIED

T0 = the moment the PodChaos object is created (aggregator clock).

| Round | Baseline (chaos-base-a) | Site 2 pod killed after round 2 (chaos-site-b) | SuperLink pod killed after round 2, run resumed (chaos-sl-a) |
|---|---|---|---|
| 1 | 0.48025 | 0.48025 | 0.48025 |
| 2 | 0.4915 | 0.4915 | 0.4915 (checkpoint; resumed from here) |
| 3 | 0.497 | 0.4915 (2/3 replies) | 0.497 |
| 4 | 0.50875 | 0.497 | 0.50875 |
| 5 | 0.51 | 0.50875 | 0.51 |
| 6 | 0.511 | 0.51 | 0.511 |

A second undisturbed run (chaos-site-a, kill not applied) gave the baseline values exactly.

- Site 2 pod: new pod +1.1 s, Ready +1.7 s, listed online +3.7 s, reconnected (online-at) +5.9 s.
  The round in progress got 2 of 3 replies and left the model unchanged (accuracy stayed 0.4915;
  the run requires 3 sites, which we take to be the reason - not checked in the logs); the run then
  continued one round behind the baseline with 3/3 replies. Fast because site 2's data is on the
  node's local disk and the image is cached.
- SuperLink pod (T0 18:36:21 UTC): new pod created 18:36:22 (+1 s), Ready 18:36:34 (+13 s, from
  Kubernetes' pod conditions, 1 s resolution). Sites reconnected on their own after 18.1 s and
  24.6 s (Mac sites) and 20.6 s (site 2), Flower's figures counted from each site's first failed
  attempt. The running ServerApp died with the pod (its Job ended in Error); the run resumed from
  its round-2 checkpoint gave rounds 3-6 identical to the baseline. No finished round was lost.
- Not measurable with Flower's online-at after a SuperLink restart: the new SuperLink reopens the
  same database and keeps each site's earlier online-at. chaos_k8s.sh therefore reads the sites'
  logs for the SuperLink drill.

Issues found on the way:
- The Chaos Mesh controller could not reach the API server at first ("dial tcp 10.43.0.1:443:
  no route to host"): pod traffic to the API endpoint (100.69.230.89:6443, this node) passes
  Oracle's INPUT chain, which ends in REJECT. Fixed with
  `-A INPUT -s 10.42.0.0/16 -p tcp -m tcp --dport 6443 -j ACCEPT` before that REJECT, live and in
  /etc/iptables/rules.v4. The namespace-scoped mode (clusterScoped: false) crash-looped on
  "timed out waiting for cache to be synced"; we think the same cause, not confirmed. The
  annotation filter is used instead.
