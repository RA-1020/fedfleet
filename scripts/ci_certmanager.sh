#!/usr/bin/env bash
# Task 2.7 on kind, before the real cluster: cert-manager issues the SuperLink's certificate from a
# name-constrained intermediate CA, the SuperLink serves it with the chain, a client that trusts
# only the root completes the TLS handshake by service name, a client with another root is
# refused, and a re-issued certificate is served after a SuperLink restart.
#   KIND_CLUSTER=chart-testing scripts/ci_certmanager.sh
# Assumes the kind cluster exists, kubectl points at it and the image fedfleet:ci is built.
# Release and namespace are both "fedfleet", so the service names fall inside the intermediate's
# name constraints (deploy/k8s/certs/intermediate.ext), exactly as on the real cluster.
set -euo pipefail
cd "$(dirname "$0")/.."
CLUSTER="${KIND_CLUSTER:-chart-testing}"
NS=fedfleet
CM_VERSION="${CM_VERSION:-v1.21.3}"
WORK="$(mktemp -d)"
t0=$(date +%s)
since() { echo "   (+$(( $(date +%s) - t0 )) s)"; }

dump() {
  echo "== failure: state"
  kubectl -n cert-manager get pods || true
  kubectl -n "$NS" get pods,certificate,certificaterequest,issuer,secret || true
  kubectl -n "$NS" describe certificate,issuer || true
  kubectl -n "$NS" logs deploy/fedfleet-superlink --tail=40 || true
  kubectl -n "$NS" logs pod/tls-check --tail=40 2>/dev/null || true
}
finish() { local status=$?; [ "$status" -ne 0 ] && dump; rm -rf "$WORK"; exit "$status"; }
trap finish EXIT

echo "== loading fedfleet:ci into kind ($CLUSTER)"
kind load docker-image fedfleet:ci --name "$CLUSTER" > /dev/null

echo "== cert-manager $CM_VERSION (Kubernetes $(kubectl version -o json | python3 -c 'import json,sys; print(json.load(sys.stdin)["serverVersion"]["gitVersion"])'))"
helm repo add jetstack https://charts.jetstack.io --force-update > /dev/null
helm upgrade --install cert-manager jetstack/cert-manager --version "$CM_VERSION" \
  -n cert-manager --create-namespace --set crds.enabled=true --wait --timeout 5m > /dev/null
kubectl -n cert-manager get pods --no-headers | awk '{print "   " $1, $3}'
since

echo "== namespace $NS (Pod Security restricted) and the intermediate CA"
kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f - > /dev/null
kubectl label namespace "$NS" pod-security.kubernetes.io/enforce=restricted --overwrite > /dev/null
mkdir -p "$WORK/root" "$WORK/other"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-384 -nodes -days 30 \
  -keyout "$WORK/root/ca.key" -out "$WORK/root/ca.pem" -subj "/CN=Test root (stands in for the Mac's CA)" 2>/dev/null
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 30 \
  -keyout "$WORK/other/ca.key" -out "$WORK/other/ca.pem" -subj "/CN=Some other root" 2>/dev/null
export KUBECTL=kubectl NS PKI_DIR="$WORK/pki" ROOT_DIR="$WORK/root" DAYS=30
deploy/k8s/certs/intermediate.sh request > /dev/null
deploy/k8s/certs/intermediate.sh sign "$WORK/pki/intermediate.csr" > /dev/null
deploy/k8s/certs/intermediate.sh install "$WORK/pki/intermediate.pem" "$WORK/root/ca.pem"
[ ! -e "$WORK/pki/intermediate.key" ] || { echo "!! the intermediate key file was not removed"; exit 1; }
since

echo "== the chart with TLS from cert-manager (SuperLink only: no site keys are needed for this test)"
helm upgrade --install fedfleet deploy/helm/fedfleet -n "$NS" --reset-values \
  -f deploy/helm/fedfleet/values-ci.yaml --set image.repository=fedfleet --set image.tag=ci \
  --set tls.enabled=true --set tls.certManager.enabled=true \
  --set 'tls.certManager.extraDnsNames={localhost}' --set 'tls.certManager.ipAddresses={127.0.0.1}' \
  --set-json 'sites=[]' > /dev/null
kubectl -n "$NS" wait certificate/fedfleet-superlink --for=condition=Ready --timeout=120s
kubectl -n "$NS" rollout status deploy/fedfleet-superlink --timeout=300s
n=$(kubectl -n "$NS" get secret fedfleet-superlink-cm -o jsonpath='{.data.tls\.crt}' | base64 -d | grep -c 'BEGIN CERTIFICATE')
[ "$n" -eq 2 ] || { echo "!! tls.crt holds $n certificates, expected 2 (certificate and intermediate)"; exit 1; }
echo "   tls.crt holds the certificate and the intermediate"
since

kubectl -n "$NS" create configmap tls-check-roots --from-file=root.pem="$WORK/root/ca.pem" \
  --from-file=other.pem="$WORK/other/ca.pem" --dry-run=client -o yaml | kubectl apply -f - > /dev/null

check() {   # check <label>: TLS handshakes from inside the cluster; prints the served serial
  kubectl -n "$NS" delete pod tls-check --ignore-not-found --wait=true > /dev/null
  cat <<YAML | kubectl apply -f - > /dev/null
apiVersion: v1
kind: Pod
metadata:
  name: tls-check
  namespace: $NS
  labels:   # admitted by the NetworkPolicy like helm test's pod
    app.kubernetes.io/name: supernode
    app.kubernetes.io/instance: fedfleet
    app.kubernetes.io/component: test
spec:
  restartPolicy: Never
  securityContext: {runAsNonRoot: true, runAsUser: 10001, seccompProfile: {type: RuntimeDefault}}
  containers:
    - name: check
      image: fedfleet:ci
      imagePullPolicy: Never
      securityContext: {allowPrivilegeEscalation: false, readOnlyRootFilesystem: true, capabilities: {drop: [ALL]}}
      volumeMounts: [{name: roots, mountPath: /roots}]
      command: ["python", "-c"]
      args:
        - |
          import grpc, ssl, sys, time
          from cryptography import x509
          def handshake(target, root):
              ch = grpc.secure_channel(target, grpc.ssl_channel_credentials(open(root, "rb").read()))
              try:
                  grpc.channel_ready_future(ch).result(timeout=15)
                  return True
              except grpc.FutureTimeoutError:
                  return False
              finally:
                  ch.close()
          ok = True
          for target in ("fedfleet-superlink:9092", "fedfleet-superlink.fedfleet.svc.cluster.local:9092"):
              good = handshake(target, "/roots/root.pem")
              print(f"{target}, trusting the root: {'handshake ok' if good else 'FAILED'}")
              ok &= good
          bad = handshake("fedfleet-superlink:9092", "/roots/other.pem")
          print(f"fedfleet-superlink:9092, trusting another root: {'ACCEPTED (wrong)' if bad else 'refused, as it should be'}")
          ok &= not bad
          pem = ssl.get_server_certificate(("fedfleet-superlink", 9092))
          print("served serial", format(x509.load_pem_x509_certificate(pem.encode()).serial_number, "x"))
          sys.exit(0 if ok else 1)
  volumes: [{name: roots, configMap: {name: tls-check-roots}}]
YAML
  kubectl -n "$NS" wait pod/tls-check --for=jsonpath='{.status.phase}'=Succeeded --timeout=120s > /dev/null \
    || { kubectl -n "$NS" logs pod/tls-check; echo "!! $1: handshake check failed"; exit 1; }
  kubectl -n "$NS" logs pod/tls-check | sed 's/^/   /'
}
secret_serial() {
  kubectl -n "$NS" get secret fedfleet-superlink-cm -o jsonpath='{.data.tls\.crt}' | base64 -d \
    | openssl x509 -noout -serial | cut -d= -f2 | tr 'A-F' 'a-f' | sed 's/^0*//'
}

echo "== handshakes against the running SuperLink"
check first
first=$(secret_serial)
since

echo "== renewal: cert-manager re-issues, the SuperLink serves the new certificate after a restart"
kubectl -n "$NS" delete secret fedfleet-superlink-cm > /dev/null
for _ in $(seq 1 30); do
  s=$(secret_serial 2>/dev/null || true); [ -n "$s" ] && [ "$s" != "$first" ] && break; sleep 2
done
[ -n "$s" ] && [ "$s" != "$first" ] || { echo "!! no new certificate after deleting the Secret"; exit 1; }
echo "   re-issued: serial $first -> $s"
kubectl -n "$NS" rollout restart deploy/fedfleet-superlink > /dev/null
kubectl -n "$NS" rollout status deploy/fedfleet-superlink --timeout=300s > /dev/null
out=$(check renewed)
echo "$out"
grep -q "served serial $s" <<<"$out" || { echo "!! the restarted SuperLink does not serve the new certificate"; exit 1; }
since
echo "ok"
