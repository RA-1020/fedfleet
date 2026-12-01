# Residency admission policy (task 7.10)

`residency.yaml` refuses any FedFleet site pod whose residency is not allowed, or that could be
scheduled outside its residency. Residency is already enforced in the tailnet (`tag:residency-*`);
this is the Kubernetes half.

## What it checks, and why at admission

At admission a pod has no node yet, so the policy cannot look at the node's labels. It checks the
pod instead:

1. the pod has the label `fedfleet.io/residency`;
2. its value is on the allowed list (today only `apac`: all sites join the Mumbai aggregator);
3. the pod's `nodeSelector` holds `fedfleet.io/residency` with the same value.

The scheduler then only places the pod on nodes labelled with that residency (the site nodes are
labelled `fedfleet.io/residency=apac` by `join-agent.sh` on the real cluster and `dev-cluster.sh` on
k3d).
The chart sets both the label and the selector from a site's `residency` value.

Scope: pods labelled `app.kubernetes.io/name=supernode`, in namespaces labelled
`fedfleet.io/residency-enforced=true`, on CREATE and UPDATE. The `helm test` pod uses the SuperNode
labels to pass the NetworkPolicy, has no site data and no site label; it is exempted by
`app.kubernetes.io/component=test`. Like the namespace and the name label, that exemption is a label
anyone who can create pods in the namespace could set; the policy guards the chart's site
Deployments against a wrong residency value, not against a namespace admin.

Failure policy `Fail` and actions `Deny, Audit`: a refused pod is never created, and the refusal is
also written to the API server's audit log when auditing is on.

## Apply (cluster admin, i.e. Rohaan)

Both objects are cluster-scoped, so the namespace admin role cannot create them:

    sudo k3s kubectl apply -f deploy/k8s/policies/residency.yaml
    sudo k3s kubectl label namespace fedfleet fedfleet.io/residency-enforced=true

The policy only checks pods when they are created or updated, so restart the site pods afterwards to
have them checked: `kubectl -n fedfleet rollout restart deploy -l app.kubernetes.io/name=supernode`
does not work (the Deployments carry no labels), use
`kubectl -n fedfleet rollout restart deploy/fedfleet-supernode-site2`.

Remove: `kubectl delete -f deploy/k8s/policies/residency.yaml`, then
`kubectl label namespace fedfleet fedfleet.io/residency-enforced-`.

## Add a region

1. Label the new region's site nodes `fedfleet.io/residency=<region>`.
2. Add `'<region>'` to the list in the second validation (`in ['apac', '<region>']`) and to its
   message, then re-apply.
3. Give the new sites `residency: <region>` in the values file.

## Tested on k3d (2 Dec 2026, k3s v1.37.2)

| Case | Expected | Result |
|---|---|---|
| A. Normal chart, then a 3-round run | admitted, run completes | 3 SuperNodes Running with residency apac; helm test Succeeded; run finished:completed, 3/3 replies, 0.2030 / 0.2485 / 0.2636 |
| B. `residency: eu` for site 2 (helm upgrade) | new pod refused, old pod keeps running | FailedCreate "residency eu is not allowed here (allowed: apac)"; the old site 2 pod kept running; restored with helm upgrade --reset-values |
| C. Only `app.kubernetes.io/name=supernode` (server dry run) | refused | "site pod has no fedfleet.io/residency label" |
| D. Label apac, nodeSelector eu (server dry run) | refused | "site pod is not pinned to nodes of its own residency (nodeSelector fedfleet.io/residency)" |
| E. Case C in a namespace without the label | admitted | admitted |
| F. `app.kubernetes.io/component=test`, no residency | admitted (helm test exemption) | admitted |

The test pods for C to F passed Pod Security "restricted", so the refusals came from this policy.
