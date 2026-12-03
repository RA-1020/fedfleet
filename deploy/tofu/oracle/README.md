# The Oracle aggregator in OpenTofu (task 2.1)

The aggregator's Oracle resources were made by hand in Hashim's tenancy (Always Free, one
compartment, region `ap-mumbai-1`). This module describes them as code **by importing them**:
`tofu plan` must report *No changes*, which proves the code matches what runs. It never creates,
changes or deletes anything:

- the API key belongs to user `fedfleet-tofu`, whose only right is
  `Allow group 'Default'/'fedfleet-tofu' to read all-resources in tenancy`, so Oracle refuses
  any write whatever this code says;
- every resource carries `prevent_destroy`;
- no `tofu apply` is needed beyond adopting the imports into the local state.

Imported: the instance `fedfleet-agg`, the VCN `fedfleet-vcn`, its public and private subnets,
both security lists, both route tables, and the internet, NAT and service gateways. The boot volume
is described through the instance (size 47 GB, 10 VPUs per GB): the provider's own boot-volume
resource requires a `source_details` block that a volume made with its instance lacks, so
importing it separately fails. The security list
is therefore checked in code too, next to `deploy/perimeter/`'s check of the host firewall.

## Use (on the operator's Mac)

1. `brew install opentofu oci-cli`; profile `FEDFLEET` in `~/.oci/config` (key
   `~/.oci/fedfleet_tofu.pem`, mode 600, never copied anywhere).
2. `cp ids.auto.tfvars.example ids.auto.tfvars` and fill in the OCIDs from
   `oci --profile FEDFLEET compute instance list -c <tenancy>` and the network equivalents.
3. `tofu init`, then `tofu plan -generate-config-out=generated.tf`: OpenTofu reads each resource
   and writes resource blocks that match it.
4. Review `generated.tf` before anything is committed: replace literal OCIDs with references
   (`var.ids.tenancy`, `oci_core_vcn.main.id`, ...), keep public addresses and keys out of the
   repository, add `lifecycle { prevent_destroy = true }`, and rename it `resources.tf`.
5. `tofu plan` until it says **No changes**; then `tofu apply` once, which only records the imports
   in the local state (no request to Oracle changes anything).

The state (`terraform.tfstate`) and `ids.auto.tfvars` stay on the Mac and are git-ignored. The
provider lock file (`.terraform.lock.hcl`) is committed, so every run uses the same provider build.

## Findings

- **SSH is open to the internet at Oracle's level.** The public subnet's security list (the VCN's
  default) admits TCP 22 from `0.0.0.0/0`, the console's default when the VCN was created, and the
  host firewall admits 22 as well. SSH accepts keys only (`sshd -T` on 2 Dec 2026: password and
  keyboard-interactive off, root without password), and all administration uses Tailscale SSH, so
  this rule is not needed. Removing it is a change to the live perimeter for Hashim's tenancy and
  is left as a separate decision; the code describes it as it is.
- The private subnet, its route table, NAT and service gateways are unused by FedFleet (created
  with the VCN by the console wizard).

## Result (3 Dec 2026)

After the cleaned resources replaced the generated file, `tofu plan` reported **11 to import,
0 to add, 0 to change, 0 to destroy**: the code matches every imported resource exactly. One
`tofu apply` then recorded the imports in the local state, and the next `tofu plan` said
**No changes**. Provider: oracle/oci 9.15.0, pinned by `.terraform.lock.hcl`.

## Notes

- 3 Dec 2026: the first API calls were refused (`NotAuthorizedOrNotFound`) although user, group,
  policy and key were all correct in the console; they succeeded after the policy was edited and
  saved again. Cause not established.
