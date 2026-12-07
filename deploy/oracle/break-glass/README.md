# Break-glass access to the aggregator without SSH (Oracle Run Command)

Day-to-day access is Tailscale SSH. If Tailscale on the aggregator breaks, Oracle Run Command is
the way back in: the instance's Oracle Cloud Agent polls Oracle for commands and runs them as
the unprivileged user `ocarun`. That makes the public SSH rule (TCP 22 from 0.0.0.0/0 in the
VCN's default security list) unnecessary.

## Oracle side (tenancy admin)

- Dynamic group `fedfleet-agg-runcommand` (Default domain), matching rule
  `instance.id = '<aggregator instance OCID>'`.
- Policy `fedfleet-agg-runcommand` (root): `Allow dynamic-group 'Default'/'fedfleet-agg-runcommand'
  to use instance-agent-command-execution-family in tenancy where request.instance.id = target.instance.id`.

Verified 7 Dec 2026: `runcommand-check-2` (created 18:23:13 UTC) was acknowledged and succeeded,
exit code 0, output `fedfleet-vcn`, `uid=999(ocarun) ... groups=...,4(adm)`, `sudo: a password is
required`. Commands created before the policy took effect stayed `Accepted` and expired; the
agent's log showed `poll command status: 200; size: 0` until a new command was created.

## Instance side (this folder)

`ocarun` has no sudo, so on its own Run Command can look but not repair. `fedfleet-ocarun`
grants exactly six commands, with fixed arguments: status and restart of `tailscaled` and `ssh`,
`tailscale status` and `tailscale up`. Install: `deploy/oracle/break-glass/install.sh` on the
aggregator. `ocarun` is in group `adm`, so it can also read the logs in /var/log and the journal
for diagnosis without further rights.

## Test through Run Command (after installing)

```
sudo -n /usr/bin/tailscale status | head -3; sudo -n /usr/bin/systemctl status tailscaled | head -3; sudo -n /usr/bin/id && echo GENERAL-SUDO-NOT-EXPECTED || echo general-sudo-refused
```

Expected: the tailnet status, `active (running)`, and `general-sudo-refused`.

Run the allowed commands exactly as listed in `fedfleet-ocarun`: sudo matches the arguments
exactly, so an extra flag such as `--no-pager` is refused. No pager starts under Run Command,
because its output is not a terminal.

## Limits

- `tailscale up` without arguments reconnects with the node's existing key. If that key were
  revoked, recovery needs a new auth key, which this path does not carry (tagged nodes' keys do
  not expire by default).
- Anyone allowed to create Run Commands on this instance in the tenancy can use these six commands.
