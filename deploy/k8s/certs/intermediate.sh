#!/usr/bin/env bash
# The cluster's intermediate CA (task 2.7), in three steps so that neither private key moves:
#
#   1. on the aggregator:  deploy/k8s/certs/intermediate.sh request
#        makes the intermediate's key (~/fedfleet-pki/intermediate.key, mode 600) and a signing
#        request (~/fedfleet-pki/intermediate.csr); the key never leaves the aggregator.
#   2. on the Mac:         deploy/k8s/certs/intermediate.sh sign intermediate.csr
#        signs the request with the root CA in certificates/ (ca.pem, ca.key; the root key never
#        leaves the Mac), with the extensions in intermediate.ext, for DAYS days (default 180),
#        and writes intermediate.pem next to the request.
#   3. on the aggregator:  deploy/k8s/certs/intermediate.sh install intermediate.pem ca.pem
#        checks the pair, creates the Secret fedfleet-intermediate-ca in namespace NS (default
#        fedfleet; tls.crt = intermediate + root, tls.key, ca.crt = root) and then deletes the
#        key file, so the key lives only in the Secret (k3s encrypts Secrets at rest).
#
# KUBECTL defaults to "sudo k3s kubectl"; CI sets KUBECTL=kubectl and PKI_DIR, ROOT_DIR.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
PKI_DIR="${PKI_DIR:-$HOME/fedfleet-pki}"
ROOT_DIR="${ROOT_DIR:-certificates}"
NS="${NS:-fedfleet}"
DAYS="${DAYS:-180}"
read -r -a K <<< "${KUBECTL:-sudo k3s kubectl}"

case "${1:-}" in
  request)
    umask 077; mkdir -p "$PKI_DIR"
    [ -e "$PKI_DIR/intermediate.key" ] && { echo "$PKI_DIR/intermediate.key exists; not replacing it"; exit 1; }
    openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
      -keyout "$PKI_DIR/intermediate.key" -out "$PKI_DIR/intermediate.csr" \
      -subj "/CN=FedFleet cluster intermediate CA" 2>/dev/null
    echo "key: $PKI_DIR/intermediate.key (stays here)"
    echo "request: $PKI_DIR/intermediate.csr (copy this one to the Mac)"
    ;;
  sign)
    csr="${2:?usage: intermediate.sh sign intermediate.csr}"
    [ -r "$ROOT_DIR/ca.key" ] && [ -r "$ROOT_DIR/ca.pem" ] || { echo "root CA not found in $ROOT_DIR"; exit 1; }
    openssl req -in "$csr" -noout -verify 2>/dev/null || { echo "the request's signature does not verify"; exit 1; }
    out="${csr%.csr}.pem"
    openssl x509 -req -in "$csr" -CA "$ROOT_DIR/ca.pem" -CAkey "$ROOT_DIR/ca.key" \
      -set_serial "0x$(openssl rand -hex 16)" -days "$DAYS" -sha384 \
      -extfile "$here/intermediate.ext" -out "$out" 2>/dev/null
    openssl verify -CAfile "$ROOT_DIR/ca.pem" "$out" >/dev/null
    echo "signed: $out (valid $DAYS days; copy it and $ROOT_DIR/ca.pem to the aggregator)"
    openssl x509 -in "$out" -noout -subject -enddate
    ;;
  install)
    crt="${2:?usage: intermediate.sh install intermediate.pem ca.pem}"; root="${3:?root ca.pem}"
    key="$PKI_DIR/intermediate.key"
    [ -r "$key" ] || { echo "$key not found (step 1 runs on this machine)"; exit 1; }
    openssl verify -CAfile "$root" "$crt" >/dev/null || { echo "$crt is not signed by $root"; exit 1; }
    [ "$(openssl x509 -in "$crt" -noout -pubkey)" = "$(openssl pkey -in "$key" -pubout)" ] \
      || { echo "$crt does not belong to $key"; exit 1; }
    tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
    cat "$crt" "$root" > "$tmp/tls.crt"
    "${K[@]}" -n "$NS" create secret generic fedfleet-intermediate-ca --type=kubernetes.io/tls \
      --from-file=tls.crt="$tmp/tls.crt" --from-file=tls.key="$key" --from-file=ca.crt="$root" \
      --dry-run=client -o yaml | "${K[@]}" apply -f -
    if command -v shred >/dev/null; then shred -u "$key"; else rm -f "$key"; fi
    echo "Secret fedfleet-intermediate-ca created in $NS; the key file was deleted"
    ;;
  *) sed -n '2,18p' "$0"; exit 2 ;;
esac
