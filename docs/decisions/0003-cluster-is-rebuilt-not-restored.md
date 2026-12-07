# 0003. The k3s cluster is rebuilt from the repository, not restored from its database (task 2.8)

Date: 3 December 2026. Status: accepted.

## Context

Task 2.8 planned MinIO and k3s snapshots. The cluster's datastore is k3s's embedded SQLite
(`/var/lib/rancher/k3s/server/db`, no etcd), so k3s's `etcd-snapshot` does not apply and a copy of
the database is the only snapshot there is. k3s's documentation requires the server token
(`/var/lib/rancher/k3s/server/token`) to restore such a copy: without the same token the snapshot is
unusable, because the token encrypts confidential data inside the datastore. The cluster also has
secrets encryption at rest (`--secrets-encryption`), whose key sits under `server/cred`. An
off-site database copy is therefore only useful together with two keys, and decision 0002 keeps
keys out of every copy.

On 3 December 2026 every object in the cluster was compared with the repository. All of them are
created by a script or manifest in `deploy/`: node labels (`install-server.sh`, `join-agent.sh`),
the namespace and its Pod Security labels and the team member's access (`access-member.yaml`),
the residency policy and the namespace label it needs (`policies/`), site 2's data volume
(`site2-data.yaml`), the Kubernetes Secret objects (made by the scripts `certs/intermediate.sh` and
`phase4-secrets.sh`, decision 0002), cert-manager, KEDA and Chaos Mesh at pinned versions (their
READMEs), the access for KEDA (`keda/rbac-member.yaml`) and FedFleet itself (the Helm chart and `values-real.yaml`). One
difference was found and fixed: KEDA had been installed with a node selector that its README's
command lacked. What no script can recreate is data: the cluster SuperLink's state database and
its run folders, on two volumes.

## Decision

- After a loss, the cluster is rebuilt in order from the repository (`deploy/k8s/REBUILD.md`), as the
  aggregator is (2.9), and its two data volumes are restored from Blob.
- The two volumes are copied out every 5 minutes by `deploy/k8s/backup/cluster_snapshot.sh` (root;
  the state database as a consistent, integrity-checked SQLite copy) and uploaded by the existing
  Blob backup under `fedfleet-cluster-backup/`. No report is signed for these practice runs.
- k3s's database, token and encryption key are never copied off the aggregator. Before a risky
  change on the same machine (an upgrade, 13.3) a root-only local archive is still taken for a fast
  rollback (`deploy/k8s/UPGRADE.md`, section 2); it is deleted afterwards.
- Agents join with a short-lived bootstrap token (`k3s token create --ttl`), which can only join
  agents and expires, never with the server token. Added after the recovery drill of 7 December
  2026: the first join (30 November) had most likely used a copy of the server's `node-token`,
  which by k3s's documentation carries the server token (inferred; the old file was not inspected).

## Consequences

- No backup depends on a key, and the Blob container holds nothing that decrypts cluster Secrets.
- A rebuild loses what the cluster only knows about itself: Helm release history, events and the
  identity of objects (new UIDs). Nothing FedFleet uses depends on them.
- Anything later added to the cluster by hand would be lost by a rebuild. Every change to the
  cluster therefore goes into a script or manifest first; the comparison above is repeated by the
  recovery drill.
- MinIO is not used: Blob storage already holds the aggregator's backups, and a second object store
  would be one more service to run and patch for the same job.
