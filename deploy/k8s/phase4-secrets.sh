#!/usr/bin/env bash
# Phase 4: the TLS material for the cluster's SuperLink and for site 2, run from the Mac in ~/fedfleet.
#   deploy/k8s/phase4-secrets.sh
# Creates (or replaces) in namespace fedfleet:
#   Secret superlink-tls  server.pem, server.key, ca.pem - a new server certificate, signed here by
#                         the project CA (certificates/ca.key never leaves this Mac), valid 90 days, for
#                         the in-cluster names (fedfleet-superlink[.fedfleet[.svc[.cluster.local]]]),
#                         the aggregator's tailnet name and address (the Mac's sites use the NodePort),
#                         and localhost (to register site keys from inside the pod).
#   ConfigMap fedfleet-ca the CA certificate (public), for the submit Job.
#   Secret site-2-auth    site.key (site 2's existing private key, piped from the Azure VM to the
#                         aggregator) and ca.pem.
# Private keys travel over SSH pipes only: never on screen, never in git, never left on disk (the
# server key exists here only in a private temporary folder, removed on exit).
set -euo pipefail
cd "$(dirname "$0")/../.."
AGG="${AGG:-fedfleet-agg}"; SITE2="${SITE2:-fedfleet-site2}"; AGG_IP="${AGG_IP:-100.69.230.89}"
[ -f certificates/ca.key ] && [ -f certificates/ca.pem ] || { echo "certificates/ca.key and ca.pem needed"; exit 1; }
WORK=$(mktemp -d); chmod 700 "$WORK"; trap 'rm -rf "$WORK"' EXIT
FQDN=$(tailscale status --json | python3 -c '
import json, sys
for p in json.load(sys.stdin).get("Peer", {}).values():
    if p["DNSName"].split(".")[0] == sys.argv[1]:
        print(p["DNSName"].rstrip(".")); break' "$AGG")
SANS="DNS:fedfleet-superlink, DNS:fedfleet-superlink.fedfleet, DNS:fedfleet-superlink.fedfleet.svc"
SANS="$SANS, DNS:fedfleet-superlink.fedfleet.svc.cluster.local, DNS:$AGG${FQDN:+, DNS:$FQDN}"
SANS="$SANS, DNS:localhost, IP:$AGG_IP, IP:127.0.0.1"
echo "== SuperLink certificate for: $SANS"
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-384 -nodes -keyout "$WORK/server.key" \
  -out "$WORK/server.csr" -subj "/CN=fedfleet-superlink" 2>/dev/null
printf 'subjectAltName = %s\nbasicConstraints = CA:FALSE\nkeyUsage = digitalSignature, keyEncipherment\nextendedKeyUsage = serverAuth\n' \
  "$SANS" > "$WORK/server.ext"
openssl x509 -req -in "$WORK/server.csr" -CA certificates/ca.pem -CAkey certificates/ca.key \
  -set_serial "0x$(openssl rand -hex 16)" -days 90 -out "$WORK/server.pem" -extfile "$WORK/server.ext" 2>/dev/null
openssl verify -CAfile certificates/ca.pem "$WORK/server.pem" >/dev/null && echo "   signed and verified (90 days)"
cp certificates/ca.pem "$WORK/ca.pem"
chmod 600 "$WORK/server.key"

echo "== creating superlink-tls and fedfleet-ca on the cluster"
COPYFILE_DISABLE=1 tar -C "$WORK" -cf - server.pem server.key ca.pem | ssh "ubuntu@$AGG" '
  set -e; d=$(mktemp -d); trap "rm -rf $d" EXIT; tar -x -C "$d"
  K="sudo k3s kubectl -n fedfleet"
  $K create secret generic superlink-tls --from-file=server.pem=$d/server.pem \
     --from-file=server.key=$d/server.key --from-file=ca.pem=$d/ca.pem --dry-run=client -o yaml | $K apply -f -
  $K create configmap fedfleet-ca --from-file=ca.pem=$d/ca.pem --dry-run=client -o yaml | $K apply -f -'

echo "== creating site-2-auth from site 2's key (Azure VM -> aggregator, by pipe)"
ssh "ubuntu@$SITE2" 'cat ~/fedfleet/keys/site-2.key' | ssh "ubuntu@$AGG" '
  set -e; d=$(mktemp -d); trap "rm -rf $d" EXIT; umask 077; cat > "$d/site.key"
  [ -s "$d/site.key" ] || { echo "no key received from site 2"; exit 1; }
  K="sudo k3s kubectl -n fedfleet"
  $K get configmap fedfleet-ca -o jsonpath="{.data.ca\.pem}" > "$d/ca.pem"
  $K create secret generic site-2-auth --from-file=site.key=$d/site.key --from-file=ca.pem=$d/ca.pem \
     --dry-run=client -o yaml | $K apply -f -'

echo "== what exists now (names of the entries only, never their contents)"
ssh "ubuntu@$AGG" 'for s in superlink-tls site-2-auth; do sudo k3s kubectl -n fedfleet get secret "$s" -o go-template="{{.metadata.name}}: {{range \$k, \$v := .data}}{{\$k}} {{end}}{{\"\\n\"}}"; done; sudo k3s kubectl -n fedfleet get configmap fedfleet-ca -o go-template="{{.metadata.name}}: {{range \$k, \$v := .data}}{{\$k}} {{end}}{{\"\\n\"}}"'
