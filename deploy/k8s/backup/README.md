# Cluster data backup (task 2.8, decision 0003)

`cluster_snapshot.sh` runs as root every 5 minutes (`fedfleet-cluster-snapshot.timer`) and copies
the cluster SuperLink's data out of its two k3s volumes into `~ubuntu/fedfleet-cluster-backup/`:

- `state/state.db` and `state_snapshot.json`: a consistent SQLite copy of `/state/state.db`, with
  its sha256 and an integrity check (`deploy/backup/state_snapshot.py`); a new copy only when the
  content changed;
- `runs/fedfleet-runs-*/`: the files the Blob backup keeps (rounds, checkpoints, model), copied
  only when newer.

The Blob backup (`deploy/backup/blob_backup.py`, as ubuntu) uploads them under
`fedfleet-cluster-backup/`; no signed report is made for these runs. k3s's own database is not
copied (decision 0003). Install on the aggregator:

```
sudo install -m 0644 deploy/k8s/backup/fedfleet-cluster-snapshot.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now fedfleet-cluster-snapshot.timer
sudo systemctl start fedfleet-cluster-snapshot.service && journalctl -u fedfleet-cluster-snapshot -n 5 --no-pager
```

Restore: `deploy/k8s/REBUILD.md`, steps 0 and 10. Stop the timer before a rebuild: the new SuperLink
writes a fresh database before its volume is restored. `state_snapshot.py` refuses a copy with fewer
runs than the snapshot it would replace (2.8 drill, 7 December 2026), so even a missed step keeps the
good copy.
