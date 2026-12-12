# Upgrading k3s on the real cluster (task 13.3)

Who: Rohaan, in a slot agreed in advance, once a k3s release newer than `v1.37.2+k3s1` is on the
stable channel. Goal: upgrade without losing a finished round and with a way back.

Nodes: the server `fedfleet-vcn` (Oracle, also the live aggregator; Tailscale name `fedfleet-agg`)
and the agent `fedfleet-site2` (Azure). Release `fedfleet` in namespace `fedfleet`,
values `deploy/helm/fedfleet/values-real.yaml`.

Times marked **measured on k3d** come from the practice on a laptop (section 8). They are not
real-cluster numbers. Steps marked **not practised** have only been written down.

## 1. Is an upgrade due?

```bash
curl -s -o /dev/null -w '%{redirect_url}\n' https://update.k3s.io/v1-release/channels/stable
```

On 2 Dec 2026 this was `v1.37.2+k3s1`, the version we run: nothing to do. On 8 Dec it was
`v1.37.3+k3s1`, and the cluster was upgraded that evening (section 9). When it is newer, read the
k3s release notes for that tag and check:

- Kubernetes moves at most **one minor version** per upgrade (1.37 to 1.38, never 1.37 to 1.39); the
  server first, an agent is never newer than the server.
- Every flag in `install-server.sh` and `join-agent.sh` still exists (`--flannel-iface`,
  `--secrets-encryption`, `--disable traefik/servicelb`, the audit-log flags).
- Notes on the embedded SQLite datastore (we do not use etcd).
- Add-ons installed on the cluster support the new Kubernetes minor: cert-manager, and KEDA or
  Chaos Mesh if installed (each lists its supported versions).

## 2. Before (all must hold, otherwise stop)

1. A pull request changes `K3S_VERSION` in **both** `deploy/k8s/install-server.sh` and
   `deploy/k8s/join-agent.sh`, as for 1.37.2; merged before the slot. `git pull` on both nodes.
2. **No run is active**, on the cluster and on the live aggregator, and the elastic queue is empty
   (`docs/RELEASE.md` section 2). Measured on k3d: a drain during a run gives no error; the run
   carries on with the remaining sites and finishes `completed` with different accuracies (section 8).
   ```bash
   sudo k3s kubectl -n fedfleet exec deploy/fedfleet-superlink -- flwr ls <connection>
   ```
3. The off-site backup is current: newest state snapshot in Blob under 10 minutes old.
   The Azure VM (fedfleet-site2) is running (`scripts/cloud_up.sh`) and stays on for the whole slot:
   draining fedfleet-vcn moves CoreDNS, local-path-provisioner and metrics-server to the agent, and
   with the VM off they would stay Pending.
4. A **baseline run** with `deploy/k8s/submit-job-real.yaml` (new `RUN_NAME`): write down the run
   id, replies per round and accuracies.
5. Rollback points, written into the slot's notes:
   - `k3s --version` on both nodes;
   - `helm history fedfleet -n fedfleet | tail -1` (the revision) and the image tag in values-real.yaml;
   - a copy of the server's datastore (practised 8 Dec 2026: k3s stopped for 11 s, both nodes stayed
     Ready, the pods kept running, the live aggregator stayed active). k3s keeps running pods when the
     service stops, so this does not stop FedFleet's pods; the live aggregator is not part of k3s:
     ```bash
     sudo systemctl stop k3s
     sudo sh -c 'umask 077; tar -czf /root/k3s-server-before-<new version>.tgz -C /var/lib/rancher/k3s/server db token cred tls'
     sudo systemctl start k3s
     sudo ls -l /root/k3s-server-before-<new version>.tgz      # must be -rw------- root root
     ```
     The archive holds the cluster's secrets (encrypted Secrets and the key to read them). `umask 077`
     makes tar create it readable by root only (the default umask would make it world-readable), and it
     lives in /root. It stays on the node and never goes to git, Blob or chat.

## 3. Drain flags

```bash
sudo k3s kubectl drain <node> --ignore-daemonsets --delete-emptydir-data --timeout=300s
```

- `--ignore-daemonsets`: DaemonSet pods (the pre-pull DaemonSet, if on) are not evicted.
- `--delete-emptydir-data`: the SuperLink and SuperNodes use emptyDir for `/tmp` and `flwr-home`;
  without it the drain refuses. Nothing in them needs keeping. The SuperLink's runs volume is a PVC
  and is not affected.
- The chart has no PodDisruptionBudget, so a drain never blocks, and nothing protects a run either
  (hence section 2, point 2).
- Site and SuperLink pods are pinned by nodeSelector (and the SuperLink's local-path volume lives on
  the server), so on a drained node they wait in `Pending` until the uncordon. Measured on k3d:
  `0/4 nodes are available: 1 node(s) were unschedulable, 3 node(s) didn't match Pod's node affinity/selector`.
- KEDA is pinned to fedfleet-vcn (`nodeSelector fedfleet.io/role=control`), so draining that node
  also stops KEDA: site 2 stays at whatever replica count it has (0 or 1) and does not follow the
  Azure VM up or down until fedfleet-vcn is uncordoned. Do not start or stop the Azure VM in that window.

## 4. Server node first (fedfleet-vcn) — practised 8 Dec 2026 (section 9)

```bash
sudo k3s kubectl drain fedfleet-vcn --ignore-daemonsets --delete-emptydir-data --timeout=300s
# on fedfleet-vcn: a transient unit, so a dropped SSH session does not kill the reinstall halfway
sudo systemd-run --unit fedfleet-k3s-upgrade --uid=ubuntu --gid=ubuntu --setenv=HOME=/home/ubuntu \
  --setenv=CONFIRM=yes --setenv=UPGRADE=yes --wait --collect --pipe /home/ubuntu/fedfleet/deploy/k8s/install-server.sh
sudo k3s kubectl get nodes -o wide                          # fedfleet-vcn VERSION = new (see below)
sudo k3s kubectl get pods -A                                # all Running except the pinned FedFleet pods
sudo k3s kubectl uncordon fedfleet-vcn
sudo k3s kubectl -n fedfleet get pods                       # SuperLink Running again
```

`UPGRADE=yes` reinstalls k3s in place with the same flags. Without it the script stops, because the
k3s ports are in use. The script still checks before and after that the live aggregator is healthy
(`fedfleet-superlink`, `fedfleet-control-api` active, `:9092` listening), and keeps the first
install's saved files (`~/iptables-before-k3s.txt` etc.) by writing new ones with an
`-upgrade-<date>` suffix. While the server is drained, cluster add-ons without a nodeSelector
(CoreDNS, local-path-provisioner, metrics-server) move to the agent.

Wait for the node's VERSION column, not for `Ready`: a cordoned node reads `Ready,SchedulingDisabled`,
so a check for " Ready" passes at once, and right after the reinstall the node still reported the old
version for a short while (8 Dec: `k3s --version` already new, node list still v1.37.2).

## 5. Then the agent (fedfleet-site2) — practised 8 Dec 2026 (section 9)

```bash
sudo k3s kubectl drain fedfleet-site2 --ignore-daemonsets --delete-emptydir-data --timeout=300s   # on the server
sudo systemd-run --unit fedfleet-k3s-agent-upgrade --uid=ubuntu --gid=ubuntu --setenv=HOME=/home/ubuntu \
  --setenv=CONFIRM=yes --setenv=UPGRADE=yes --wait --collect --pipe \
  /home/ubuntu/fedfleet/deploy/k8s/join-agent.sh <server Tailscale IP>                           # on fedfleet-site2
sudo k3s kubectl get nodes -o wide                                                                 # both Ready, both new
sudo k3s kubectl uncordon fedfleet-site2
```

Site 2's SuperNode is Pending while the node is drained (measured on k3d: back Ready 3 s and online
in the SuperLink 11 s after the uncordon).

## 6. After

1. The same run as the baseline (`submit-job-real.yaml`, new `RUN_NAME`): same replies, **identical
   accuracies**. On k3d the accuracies are identical from run to run, so any difference is a finding.
2. `helm test fedfleet -n fedfleet`
3. The chaos drill once: site kill, `deploy/k8s/chaos/README.md` with `podkill-site2.yaml`.
4. A NOTES.md line: versions before and after, drain and upgrade times per node, the two runs.

## 7. Rollback

- **Chart or image:** `helm rollback fedfleet <revision> -n fedfleet`, or put the old tag back in
  values-real.yaml and `helm upgrade --install fedfleet deploy/helm/fedfleet -n fedfleet --reset-values -f deploy/helm/fedfleet/values-real.yaml`.
- **k3s (not practised):** revert the version pull request, then rerun the scripts with
  `UPGRADE=yes`, the agent first, then the server (the agent must never be newer than the server).
  Kubernetes does not promise that an older server reads a datastore written by a newer one. If the
  old server does not start: `sudo systemctl stop k3s`, put back `db` from the archive of section 2,
  start. As root, with k3s stopped: move the new `db` aside first, so no newer file (such as a WAL)
  is left next to the old ones, then extract only `db`:
  `sudo mv /var/lib/rancher/k3s/server/db /var/lib/rancher/k3s/server/db.after-upgrade` and
  `sudo tar -xzf /root/k3s-server-before-<new version>.tgz -C /var/lib/rancher/k3s/server db`.
  Anything created in the cluster after the archive is then lost.
- **Cannot be undone:** runs started during the window, and anything the new version changed in the
  datastore if the archive is not restored.
- **Flower:** not part of this runbook (decided 2 Dec 2026); a Flower upgrade is its own task.
  A new Flower can change the SuperLink's database, which no image rollback undoes; read its
  release notes for that before any bump.

## 8. Measured on k3d (2 Dec 2026, k3s v1.37.2+k3s1) — not real-cluster numbers

k3d cannot upgrade a node in place, so only the drain was practised: agent-2 (site 2) drained during
a run (3 rounds, `min-nodes` 2, the default), held 113 s, uncordoned.

| Step | Measured on k3d |
|---|---|
| `kubectl drain` (site 2's SuperNode and the local-path-provisioner evicted) | 8 s |
| SuperLink shows 2 sites online | about 20 s after the drain started |
| site 2 pod Ready after the uncordon | 3 s |
| SuperLink shows 3 sites online after the uncordon | 11 s |

- The run: round 1 had 3/3 replies before the drain; rounds 2 and 3 had 2 replies; it finished
  `completed` with 0.2030 / 0.2576 / 0.3242 instead of 0.2030 / 0.2485 / 0.2636. No error anywhere:
  the only sign is `nodes_replied` in rounds.jsonl. The submit Job (on another node) succeeded.
- After the uncordon: `helm test` Succeeded; a new run had 3/3 replies and 0.2030 / 0.2485 / 0.2636.
- Not practised on k3d: an in-place k3s upgrade, draining the server node, the datastore archive and
  its restore, the k3s rollback, the chaos drill.

## 9. Real cluster, 8 Dec 2026: v1.37.2+k3s1 to v1.37.3+k3s1 - VERIFIED

Slot 20:23-21:05 PKT (15:23-16:05 UTC), Rohaan. Version PR #110. Kubernetes 1.37.2 to 1.37.3, a patch
release; its notes list kine v0.17.8 and SQLite 3.54.1 and no removed flags. Hybrid federation: sites
0 and 1 on the Mac through NodePort 30092, site 2 in the cluster on fedfleet-site2.

Before: both nodes v1.37.2+k3s1 (f6973cb8), Ready; Helm revision 1; image sha-3246273; no run on the
cluster or the live aggregator, elastic queue empty (only two old files under `queue/failed/`); state
snapshot 1 min 23 s old, cluster snapshot 4 min 23 s old.

| Step | fedfleet-vcn (server) | fedfleet-site2 (agent) |
|---|---|---|
| Datastore archive (k3s stopped) | 11 s; archive 7.2 MB, `-rw------- root root` | - |
| Drain | 32 s (KEDA, Chaos Mesh controller, SuperLink to Pending/agent) | 32 s |
| Reinstall (systemd unit runtime) | 2 min 46 s | 27.6 s |
| Node reports the new version | under 2 min after the reinstall (not timed: the readiness loop matched `Ready,SchedulingDisabled`) | 2 s after the reinstall |
| FedFleet pod Ready after uncordon | SuperLink: under 1 min (not timed) | site 2: 4 s |

- The live aggregator (fedfleet-superlink, fedfleet-control-api, :9092) and the live site 2
  (fedfleet-site) stayed active throughout, per the scripts' own checks before and after.
- After the server upgrade k3s ran a `helm-install-gateway-api-crd` job (the release bumps the
  bundled Gateway API to 1.7.0); it completed. FedFleet does not use Gateway API.
- After both drains nearly all pods ran on fedfleet-vcn; the scheduler does not move them back.

Runs (`submit-job-real.yaml`, 3 rounds, same config):

| Round | Before: upgrade-before (15465671970790546105) | After: upgrade-after (3986026465772656151) |
|---|---|---|
| 1 | 3/3, 0.48025, 33.8 s | 3/3, 0.48025, 30.2 s |
| 2 | 3/3, 0.4915, 28.7 s | 3/3, 0.4915, 22.4 s |
| 3 | 3/3, 0.497, 26.0 s | 3/3, 0.497, 20.2 s |

Both `finished:completed`; accuracies identical. `helm test` after: Succeeded.

Chaos drill after (`scripts/chaos_k8s.sh site upgrade-chaos`, 6 rounds, site 2 pod killed after
round 2): new pod +0.9 s, Ready +3.3 s, 1 site listed online +8.1 s, site 2 reconnected
(online-at) +11.7 s. Rounds 0.48025 / 0.4915 / 0.4915 (2/3 replies) / 0.497 / 0.50875 / 0.51, the
same as the 30 Nov drill (chaos-site-b). Recovery was slower than on 30 Nov (Ready +1.7 s, online-at
+5.9 s); one run each, so not attributed to the upgrade.

Not done: the k3s rollback (section 7) was not needed and stays unpractised. The archive
`/root/k3s-server-before-v1.37.3.tgz` stays on fedfleet-vcn until the next upgrade.

## 10. Found 12 Dec 2026: the v1.37.3 upgrade left a Helm job in a loop - FIXED (workaround)

What was seen: the D3 load test's lowest level (2 console users) measured the aggregator at 78% CPU.
With no load at all, `top` showed `k3s server` at 56% of a core on average since boot and a `helm`
process at 83%; `kubectl get events -n kube-system` showed `job/helm-install-gateway-api-crd`
completing, being suspended, resumed and re-run about every 9 seconds.

Cause: a known bug in k3s v1.37.3+k3s1 (k3s-io/k3s#15097, #15100, #15101). Its klipper-helm image
(`v0.14.0-build20261106`, the one in our events) passes `--force-conflicts` with server-side apply
off, so the packaged `gateway-api-crd` chart fails every upgrade and helm-controller retries it
for ever. It started with our upgrade of 8 Dec (section 9). The check in section 6 looked at nodes,
pods and a round, not at CPU, so it was missed; add `vmstat 5 6` (idle above 80% with no run) to
the checks after any upgrade.

Workaround (12 Dec 2026, on fedfleet-vcn), as reported in k3s-io/k3s#15100:

```bash
sudo touch /var/lib/rancher/k3s/server/manifests/gateway-api-crd.yaml.skip
sudo k3s kubectl -n kube-system patch helmchart gateway-api-crd --type=merge -p '{"spec":{"forceConflicts":false}}'
```

Result: no new job after the patch; idle CPU 80 to 90% with no load (it was 7 to 55%). The low
level then measured 32% CPU on average (was 78%). Nothing is uninstalled: the Gateway API CRDs stay,
and nothing in this cluster uses them.

Undo it when upgrading to a k3s release with the fix (klipper-helm v0.14.1 or later; k3s
v1.37.4-rc1 is the first build with it, a release candidate on 12 Dec): delete the `.skip` file,
and after the upgrade check that the job runs once and stops. While the `.skip` file is there, k3s
does not apply updates to that packaged chart.
