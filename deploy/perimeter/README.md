# Network perimeters (task 7.9)

FedFleet has four network perimeters. Three are kept as code in this repository; the fourth is
recorded here in words because it lives in a console the owner cannot reach from the repo.

| Perimeter | Where it is kept | How it is checked |
| --- | --- | --- |
| Tailnet policy (who may reach which port inside the tailnet) | `deploy/tailscale/policy.hujson` | Tailscale runs the policy's `tests` on every save |
| Oracle host firewall on `fedfleet-agg` (iptables INPUT) | `oracle-input.rules` | `scripts/perimeter_check.py`: live rules and `/etc/iptables/rules.v4` |
| Azure NSG `fedfleet-site2-nsg` on `fedfleet-site2` | `azure-nsg.json` | `scripts/perimeter_check.py` |
| Oracle VCN security list | Not in code (Hashim's tenancy) | By hand in the console |

The Kubernetes NetworkPolicy for the chart is in `deploy/helm/fedfleet/templates/networkpolicy.yaml`
and is tested with the chart.

## Running the check

```
python scripts/perimeter_check.py
```

It only reads: `sudo iptables -S INPUT` and `/etc/iptables/rules.v4` over SSH on the aggregator,
and `az network nsg rule list` for the NSG. Each perimeter prints `OK` or `DIFF` with the missing
and extra rules; the exit code is 1 if anything differs. After an intended change, run it with
`--update`, review `git diff`, and commit the new files in a pull request.

On the aggregator only the rules we own are compared. The jumps that k3s (`KUBE-*`) and
tailscaled (`ts-input`) insert at run time are left out, because those programs manage them.

## What the rules allow (as captured on 1 December 2026)

Oracle host firewall, in order: everything from the tailnet interface; replies to connections
the VM opened; ICMP; loopback; new SSH connections on port 22 from any address; the k3s API
(6443) from the pod network 10.42.0.0/16 only, added so that pods such as Chaos Mesh can reach
the API server; everything else is rejected.

Azure NSG: one rule of our own, `tailscale-peer-relay`, allowing UDP 40000 inbound for
Tailscale's direct connections, from two specific public addresses only. Specific addresses are
not written into git; `azure-nsg.json` keeps their count and a short SHA-256, so the check still
reports any change to them. There is no inbound SSH rule, so the Azure site is reachable
only through the tailnet. Azure's default rules (priority 65000 and up) deny all other inbound
traffic from the internet.

## Open points

- Port 22 on the Oracle host firewall accepts SSH from any address. Whether it is reachable from
  the internet depends on the VCN security list, which Oracle's default opens to 0.0.0.0/0 for
  port 22. This has not been checked. Every login is done through Tailscale SSH, so the public
  rule is not needed; removing it is left to a planned change with console access at hand,
  because a mistake would lock the VM out.
- The VCN security list is not captured here. To capture it, the tenancy owner can export the
  ingress rules from Networking > Virtual cloud networks > the VCN > Security lists.
