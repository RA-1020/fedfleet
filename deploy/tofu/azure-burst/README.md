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

## Results

Not run yet.
