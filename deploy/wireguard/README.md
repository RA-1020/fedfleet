# WireGuard fallback for the Azure site (task 2.5)

All FedFleet traffic runs over Tailscale. If Tailscale fails on the Azure site (its daemon stops,
or it cannot reach Tailscale's coordination service), site 2 can no longer reach the aggregator.
This fallback is a direct WireGuard tunnel between the two machines that carries site 2's
connection to the SuperLink's fleet port (9092) and nothing else, raised by hand with one command
on each side.

```
aggregator (Oracle)                                  Azure site
  wgff 10.99.0.1  ── UDP, dials out ──────────────▶  wgff 10.99.0.2, listens on UDP 51820
  10.99.0.1:9092 is forwarded to the SuperLink         /etc/hosts: fedfleet-agg -> 10.99.0.1
  (which listens on the Tailscale address)             (the certificate's DNS:fedfleet-agg still matches)
```

## Scope and limits

- It covers site 2's federation traffic when Tailscale is down **on the Azure site**. The
  aggregator keeps Tailscale: the live SuperLink listens on its Tailscale address, and the
  laptop's two sites reach it over Tailscale.
- It does not carry the k3s cluster: the cluster's nodes are addressed by their Tailscale
  addresses, so with Tailscale down on the Azure node that node goes NotReady. The cluster's
  fallback would need the nodes re-addressed, which is out of scope.
- Management of the Azure site without Tailscale (no SSH, which is Tailscale SSH) goes through
  `az vm run-command invoke`, which uses Azure's control plane.

## Security

- Each machine makes its own private key (`/etc/wireguard/fedfleet.key`, root, mode 600); only
  public keys are exchanged.
- Only the Azure site listens. The aggregator dials out, so Oracle's security list and the
  aggregator's firewall stay closed; the reply is admitted as ESTABLISHED.
- The Azure NSG admits UDP 51820 from the aggregator's public IP only, and only while the fallback
  is in use: the rule is added for a drill or an outage and removed afterwards, so
  `scripts/perimeter_check.py` stays unchanged.
- On the aggregator the tunnel admits one thing: TCP 9092 from 10.99.0.2, forwarded to the
  SuperLink. The SuperLink still requires TLS and site 2's key.
- `up` schedules its own `down` (default 30 minutes; `TTL=0` keeps it), and nothing is saved to
  the firewall's boot rules, so a forgotten tunnel disappears.

## Use

```
# once, on each machine (prints the public key to give to the other side)
sudo apt-get install -y wireguard-tools
sudo deploy/wireguard/wg-fallback.sh keygen

# Azure NSG, from the Mac (aggregator's public IP only)
az network nsg rule create -g fedfleet-rg --nsg-name fedfleet-site2-nsg -n wgff-from-agg \
  --priority 310 --direction Inbound --access Allow --protocol Udp \
  --source-address-prefixes <aggregator public IP>/32 --destination-port-ranges 51820

# Azure site, then the aggregator
sudo deploy/wireguard/wg-fallback.sh up site <aggregator public key>
sudo deploy/wireguard/wg-fallback.sh up agg  <site public key> <Azure site public IP>
sudo systemctl restart fedfleet-site     # on the Azure site, so it reconnects through the tunnel

# afterwards: down on both, delete the NSG rule, restart fedfleet-site
sudo deploy/wireguard/wg-fallback.sh down
az network nsg rule delete -g fedfleet-rg --nsg-name fedfleet-site2-nsg -n wgff-from-agg
```

## Drill (2 December 2026)

Both phases used the live federation (aggregator on Oracle, sites 0 and 1 on the Mac, site 2 on
the Azure VM), with runs started through the gateway (`"min_nodes": 3`).

| Phase | Site 2's path | Run | Rounds | Sites replying per round | Round time |
|---|---|---|---|---|---|
| A | tunnel, Tailscale still up | `fedfleet-runs-wg-a` | 2 | 1 of 3, then 3 of 3 | 75.7 s in round 1 |
| B | tunnel, `tailscaled` stopped on site 2 | `fedfleet-runs-wg-b` | 3 | 3 of 3 in every round | 21.7 s, 20.8 s, 19.6 s |

- Phase B is the test of the fallback. `tailscaled` was stopped on the Azure site (with a timer
  to start it again after 10 minutes); `systemctl is-active tailscaled` returned `inactive`, and
  site 2's only connection to port 9092 was to 10.99.0.1, before the run started. Every round
  received site 2's update with nothing dropped, and the tunnel's byte counters on the
  aggregator rose from 465,056 / 799,552 after phase A to 1,015,284 / 1,562,956.
- In phase A's first round the update that arrived was site 2's, sent through the tunnel; the
  two Mac sites, which use Tailscale, were dropped after the round timeout. Each Mac site had
  logged one failed connection attempt. The cause was not established; the most likely
  explanation is that both were reconnecting when the run started. It did not recur in the
  following four rounds.
- While the tunnel was up and Tailscale was running, Tailscale used it as a direct path
  (`direct 10.99.0.1:41641`). After `down`, Tailscale returned to its usual path within a minute,
  but the first restart of `fedfleet-site` failed with Flower exit code 305 (no connection to
  the SuperLink). systemd restarted it 10 seconds later and it reconnected over Tailscale with
  the same SuperNode ID. Returning to Tailscale therefore costs one automatic restart.
- Afterwards: `down` on both machines left no interface, NAT rule or INPUT rule; the NSG rule
  `wgff-from-agg` was deleted, leaving only `tailscale-peer-relay`; the VM was deallocated.
