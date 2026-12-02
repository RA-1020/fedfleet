# 0002. Cluster secrets are regenerated, not stored (task 2.7, SOPS half)

Date: 2 December 2026. Status: accepted.

## Context

Task 2.7 planned cert-manager for in-cluster certificates (done, `deploy/k8s/certs/README.md`) and
SOPS, so that the cluster's Secrets could be kept in git, encrypted, and restored by the rebuild
drill (2.9) with one command. The Secrets worth keeping that way are private keys: site 2's
authentication key (`site-2-auth`) and the intermediate CA's key (`fedfleet-intermediate-ca`).
The project's rule is that private keys never go into git, and this decision keeps that rule
without an exception for encrypted copies.

## Decision

No secret material is kept in the repository, encrypted or not. Each Secret has one place where
it is made, and a reviewed script recreates it from there:

| Secret (namespace fedfleet) | Holds | Made where | Recreated by |
| --- | --- | --- | --- |
| `fedfleet-superlink-cm` | SuperLink certificate and key | cert-manager, in the cluster | cert-manager, automatically (delete the Secret to force it) |
| `fedfleet-intermediate-ca` | intermediate CA certificate and key | key on the aggregator; signed on the Mac | `deploy/k8s/certs/intermediate.sh request`, `sign`, `install`: a new key and certificate; sites are unaffected, they trust the root |
| `site-2-auth` | site 2's private key and the root certificate | the key on the Azure site; the root on the Mac | `deploy/k8s/phase4-secrets.sh`, which pipes the key from the Azure site to the aggregator without storing it elsewhere. If the Azure site is lost, a new key (`deploy/tls/make_site_key.py`) is registered with `deploy/k8s/phase4-register.sh` |
| `superlink-tls` (kept as the fallback) | the hand-signed SuperLink certificate | the Mac (`phase4-secrets.sh`) | the same script; removed once the cert-manager certificate has served a run |
| ConfigMap `fedfleet-ca` | the root certificate (public) | the Mac | `phase4-secrets.sh`, from `certificates/ca.pem` |

Outside the cluster the same rule already holds: the API token, the Blob SAS, the report signing
key and the function key each live in one mode-600 file or one app setting, never in git.

## Consequences

- The rebuild drill (2.9) runs these scripts in order instead of decrypting one file. It needs
  the operator's Mac (for the root CA) and SSH to the aggregator and the Azure site.
- Nothing in git can leak a key, so the repository can be shared with reviewers and teammates
  without a key-management step, and no one besides the operator needs a decryption key.
- k3s already encrypts Secrets at rest on the aggregator (enabled at install, 30 November).
- The one secret that cannot be regenerated without effect on others is the root CA key
  (`certificates/ca.key` on the operator's Mac): losing it means a new root, new certificates and
  the new `ca.pem` on every site. It is kept on the Mac under FileVault; an offline copy is the
  operator's decision and is not part of the repository.
- SOPS and age are not installed as project tools. If the project later needs to share secrets
  among several operators, this decision should be revisited.
