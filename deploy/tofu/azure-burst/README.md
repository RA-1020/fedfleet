# Azure burst nodes for the k3s cluster (task 2.2)

A template for extra cluster capacity on Azure: `tofu apply` creates one or two B2s VMs that join
the tailnet and the k3s cluster by themselves at first boot, and `tofu destroy` removes them. It
replaces joining a hand-made VM with `deploy/k8s/join-agent.sh`. Run it through
`scripts/burst.sh`, which creates the join token, applies, waits for the nodes and times each step.

Unlike `deploy/tofu/oracle` (import only, nothing created), this module creates everything it
describes, in its own resource group `fedfleet-burst-rg`, so a destroy cannot touch site 2
(`fedfleet-rg`) or anything else.

## What it creates

| Resource | Notes |
|---|---|
| Resource group `fedfleet-burst-rg` | site 2's region (`indiasouthcentral`); tags per `docs/TAGGING.md` (`component=cluster`, `env=test`, `managed-by=tofu`) |
| VNet `10.60.0.0/16`, subnet `nodes` | apart from k3s's `10.42/10.43` and Tailscale's `100.64/10` |
| NSG with no rules | Azure's defaults deny all inbound from the internet; the node is reached only over Tailscale |
| Standard static public IP per node | explicit outbound access: new virtual networks get private subnets without default outbound access, and first boot must reach Tailscale, get.k3s.io and GitHub |
| `fedfleet-burst-<n>`: Standard_B2s, Ubuntu 24.04 x86, 30 GB disk | x86 because Azure refused the Arm B2ps_v2 in this region in the 2.9 drill |

The node registers in k3s as `fedfleet-burst-<n>` with labels `fedfleet.io/cloud=azure`,
`fedfleet.io/role=burst` and `fedfleet.io/residency=apac`, and no `fedfleet.io/site` label, so
site pods (pinned by site) and the pre-pull DaemonSet stay off it until something selects it.

## Secrets

- **Tailscale:** a one-off, ephemeral, pre-approved auth key tagged `tag:site` and
  `tag:region-ap-indiasouthcentral` (the tags that already have the k3s grants in
  `deploy/tailscale/policy.hujson`). Ephemeral: the node leaves the tailnet when the VM is deleted.
- **k3s:** a bootstrap token made on the aggregator for each `up` (30 minutes; agents only), never
  the server token (decision 0003). It stays in `/root/k3s-token` on the node, because k3s-agent
  waits for that file at every start; once joined, an expired token is enough (2.8 drill).
- Both reach the VM as Azure custom data. Azure keeps custom data with the VM and the local Tofu
  state holds it too (gitignored, Mac only); both secrets are spent or expired by then. First boot
  deletes its local copies.

## Use

```
cp deploy/tofu/azure-burst/burst.auto.tfvars.example deploy/tofu/azure-burst/burst.auto.tfvars   # fill in
az vm list-usage -l indiasouthcentral --query "[?contains(name.value,'BS') || name.value=='cores']" -o table
scripts/burst.sh up 1          # needs ~/.fedfleet-ts-burst-key (top of scripts/burst.sh)
scripts/burst.sh verify        # a restricted test pod on the burst node
scripts/burst.sh down          # drain, remove from k3s, tofu destroy
```

Cost: B2s at $0.0448 an hour (Azure Retail Prices API, Central India as the stand-in region, as
for site 2) plus a Standard public IP at roughly $0.005 an hour (not yet checked against the price
list), so a one-hour burst costs about 5 cents.

Quota: the Students subscription allows 4 vCPUs of the B-series family in this region, and site 2
counts as 2 even while deallocated (seen on 7 December; it may be a delayed usage figure). So
`up 1` while site 2 is kept, `up 2` only with a larger quota.

## Results

**Run 1 (7 December 2026) - VERIFIED.** `up 1`: apply 144 s (resource group 28 s, network about
24 s, VM 56 s, plus the time at the confirmation prompt), then 39 s from the end of the apply to
`fedfleet-burst-1` Ready in k3s (labels burst, azure, apac; same k3s version as the cluster):
183 s in all. `verify` three times: a restricted test pod Ready on the burst node in 5, 3 and 4 s
(pod addresses 10.42.3.x, so the pod network reached it). `down`: drained and removed from k3s in
6 s; the destroy itself took about 100 s (VM 37 s, resource group 23 s), all 8 resources removed.
The Tailscale key file was deleted after use; the join token was a 30-minute bootstrap token.

Found in run 1 and fixed: the timeline counted the time spent at Tofu's confirmation prompts (the
destroy showed 1825 s, about 28 minutes of which was the open prompt); `burst.sh` now asks itself
and times only from the confirmation. And the subnet kept Azure's implicit outbound access (the
provider's default); it is now private, so first boot reaches the internet only through the
explicit public IP.

**Run 2 (7 December 2026) - VERIFIED,** with the private subnet and the fixed timeline (timed from
the confirmation): apply 132 s (resource group 28 s, network about 37 s, VM 48 s), then 56 s to
`fedfleet-burst-1` Ready: 188 s in all. So first boot reached Tailscale, get.k3s.io and GitHub
through the explicit public IP alone. Test pod Ready on the burst node in 7 s. `down`: removed from
k3s in 5 s, destroy 139 s, resource group gone.

| | Run 1 | Run 2 (private subnet) |
|---|---|---|
| Apply | 144 s (includes the prompt) | 132 s |
| End of apply to Ready | 39 s | 56 s |
| Test pod Ready | 5, 3, 4 s | 7 s |
| Remove from k3s, destroy | 6 s, about 100 s | 5 s, 139 s |

The Tailscale nodes are ephemeral but still listed for a while after the destroy: Tailscale removes
ephemeral devices 30 to 60 minutes after their last activity (its documentation), unless they log
out, which a deleted VM cannot do. Each burst node therefore stays in the admin console for up to
an hour, offline and unable to rejoin (its key was one-off).
