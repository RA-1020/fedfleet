# SuperLink certificate from cert-manager (task 2.7)

The cluster's SuperLink gets its TLS certificate from cert-manager instead of a certificate signed
by hand on the operator's Mac. The live federation (systemd) keeps its own certificates.

## Design

```
root CA            certificates/ca.pem + ca.key   on the Mac only; sites trust ca.pem (unchanged)
  └─ intermediate  Secret fedfleet-intermediate-ca  key made on the aggregator, never moved;
       │                                            DNS name constraints, 180 days
       └─ SuperLink certificate                     cert-manager, 30 days, renewed 10 days early,
                                                    Secret fedfleet-superlink-cm
```

- **Neither private key moves.** The intermediate's key is made on the aggregator; only its
  signing request goes to the Mac and only the signed certificate comes back. The root key stays
  on the Mac, as before. After the Secret is created, the key file on the aggregator is deleted,
  so it lives only in the Secret (k3s encrypts Secrets at rest).
- **Name constraints, DNS only.** The intermediate can only sign certificates for `localhost`,
  `fedfleet-superlink`, `fedfleet-agg`, `*.tail5de149.ts.net`, `*.fedfleet`, `*.fedfleet.svc`
  and `*.fedfleet.svc.cluster.local` (`intermediate.ext`). IP-address constraints are not used:
  gRPC's TLS library refuses every connection through an intermediate that has them
  ("unsupported name constraint type"; tested 2 December 2026). IP addresses in the SuperLink
  certificate are therefore not constrained. The root is trusted only by FedFleet's own sites and
  CLI, so a leaked intermediate could only impersonate FedFleet servers to FedFleet clients.
- **The chain is served.** cert-manager writes the certificate followed by the intermediate into
  `tls.crt`, and Flower's SuperLink passes that file to gRPC as its certificate chain (Flower
  1.38, `flwr/supercore/grpc.py`), so a site that trusts only the root can verify it.
- **Renewal needs a planned restart.** The SuperLink reads its certificate only at start-up. A
  renewed certificate is served after `kubectl -n fedfleet rollout restart deploy/fedfleet-superlink`,
  between runs. The certificate is renewed 10 days before it expires, which leaves that long to
  restart.
- **cert-manager v1.21.3 on Kubernetes 1.37.** cert-manager 1.21 lists Kubernetes 1.33 to 1.36 as
  supported; 1.37 is one minor version above. The CI job `cert-manager`
  (`scripts/ci_certmanager.sh`) runs the whole chain on kind with Kubernetes 1.37 first. Nothing
  is installed on the real cluster until it passes.

## What the CI job checks

On a kind cluster with Kubernetes 1.37: cert-manager installs and becomes ready; the three
intermediate steps below run with a test root and leave no key file; the chart's Certificate
becomes Ready and `tls.crt` holds the certificate and the intermediate; from a pod in the cluster,
a client trusting only the root completes the TLS handshake with the running SuperLink by short and
by full service name, and a client trusting another root is refused; after the Secret is deleted,
cert-manager issues a new certificate, and after a restart the SuperLink serves it.

## On the real cluster

Live since 2 December 2026 (release revision 4): cert-manager v1.21.3 installed; intermediate
signed for 180 days (to 31 May 2027; the root is valid to October 2027); the SuperLink serves a
30-day certificate from it. Checked: `tls.crt` holds 2 certificates and `ca.crt` is the root; the
SuperLink's own control port answered `flwr supernode ls` through `/tls/ca.pem`; from the Mac,
`fedfleet-agg:30092` completed the TLS handshake against `certificates/ca.pem`. The exporter
reports the served certificate's days left and two alerts fire when a restart is due
(under 9 days) or urgent (under 2 days).

Steps, as they were run:

1. Install cert-manager (cluster admin):
   `helm upgrade --install cert-manager jetstack/cert-manager --version v1.21.3 -n cert-manager --create-namespace --set crds.enabled=true --wait`
2. Intermediate, in three steps:
   - aggregator: `deploy/k8s/certs/intermediate.sh request`
   - Mac: copy `~/fedfleet-pki/intermediate.csr` over, `deploy/k8s/certs/intermediate.sh sign intermediate.csr`
   - aggregator: copy `intermediate.pem` and `certificates/ca.pem` over,
     `deploy/k8s/certs/intermediate.sh install intermediate.pem ca.pem`
3. Switch the release: `--set tls.certManager.enabled=true` (or set it in values-real.yaml), between
   runs; the site keeps trusting the same root, so nothing changes on the sites.
4. Check: the Certificate is Ready and a site reconnects. To go back, set it to false again; the
   hand-made Secret `superlink-tls` is kept until the new one has served a run.
