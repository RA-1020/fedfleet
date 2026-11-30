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
