# Patch automation (task 15.6)

Two kinds of update reach FedFleet, and each has its own path.

| What | How it is updated | Who acts |
| --- | --- | --- |
| Code dependencies, pinned GitHub Actions, the image's base digest, CI tool versions (promtool, Helm, kind, cert-manager) | Renovate opens pull requests on Monday mornings (`renovate.json`); CI must pass before merging | Reviewed and merged by hand |
| Ubuntu packages on the VMs | Unattended upgrades install security updates daily (Ubuntu's default, kept) | Nothing, except restarts and reboots |
| Restarts and reboots those updates need | Never automatic; reported by the exporter and four alerts | Done by hand, between runs |

## Why nothing restarts by itself

On 2 December 2026 the daily upgrade on the aggregator replaced Python 3.12 and other libraries
at 06:12 UTC, and `needrestart` then restarted the SuperLink, control API, exporter, backup and
elasticity controller at 06:13 UTC. No run was in progress, but one would have been cut short.
So FedFleet's own units (`fedfleet-*`) are left out of needrestart's automatic restarts, and
automatic reboots stay off. Other services are restarted as before.

Until a service is restarted it keeps using the old copy of the library in memory, so a
security fix to that library is not in effect for it. The alerts make sure that gap closes
within days.

## Files

| File | Installed as | Purpose |
| --- | --- | --- |
| `52fedfleet-unattended` | `/etc/apt/apt.conf.d/52fedfleet-unattended` | No automatic reboot; old kernels removed |
| `needrestart-fedfleet.conf` | `/etc/needrestart/conf.d/fedfleet.conf` | `fedfleet-*` units are not restarted automatically |
| `patch_status.py` + `fedfleet-patch-status.{service,timer}` | systemd, aggregator only | Hourly: pending reboot, services on old libraries, waiting security updates, written to `/var/lib/fedfleet/patch-status.json` |

The exporter reads that file and serves `fedfleet_host_reboot_required`,
`fedfleet_host_restart_pending`, `fedfleet_host_service_restart_pending{service}`,
`fedfleet_host_security_updates_pending` and `fedfleet_host_patch_status_age_seconds`.

| Alert | Fires when |
| --- | --- |
| `FedFleetRestartPending` | a FedFleet service has run on replaced library code for 2 days (others, such as dbus, which needrestart never restarts, wait for the next reboot) |
| `FedFleetRebootRequired` | a reboot has been pending for 3 days |
| `FedFleetSecurityUpdatesPending` | security updates have waited 2 days (unattended upgrades not working) |
| `FedFleetPatchStatusStale` | the hourly check has not run for 3 hours |

## Install

```
sudo deploy/patching/install.sh agg     # on the aggregator
sudo deploy/patching/install.sh site    # on the Azure site (configs only; it has no exporter)
DRY=1 deploy/patching/install.sh agg    # show what would change
```

The script is idempotent and ends by printing what is in force.

## Restarting and rebooting by hand

Check that no run is in progress (the Grafana dashboard, or `ls -t ~/fedfleet-runs*/ | head`),
then:

```
cat /var/lib/fedfleet/patch-status.json               # what is waiting
sudo systemctl restart fedfleet-superlink fedfleet-control-api   # the services it lists
sudo systemctl start fedfleet-patch-status.service    # refresh, so the alert clears
sudo reboot                                           # only if reboot_required is true
```

The Mac sites reconnect by themselves after a SuperLink restart or a reboot. The Azure site is
patched the same way while it is up; it is deallocated most of the time, so its updates install
on the first daily timer after it starts.
