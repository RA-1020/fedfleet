"""Prometheus exporter for FedFleet's per-round metrics (standard library only).

Reads every rounds.jsonl under the metrics folders and serves the latest round of each run,
plus running totals, in Prometheus text format on /metrics:

    python deploy/monitoring/fedfleet_exporter.py --listen 100.69.230.89:9101

It runs beside the aggregator, not inside it: a run's ServerApp is a short-lived process,
while this keeps serving between runs. It only reads files, so it cannot disturb training.
Rows without a "cost" column (runs before cost metering) are costed with the rate card.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from fedfleet.cost import load_rates, round_cost  # noqa: E402

DEFAULT_GLOBS = ["~/fedfleet-runs*/rounds.jsonl", "~/fedfleet-runs*/*/rounds.jsonl"]



def site_label(s: dict) -> str:
    """A site's label: its partition number; a site that joined with its own data has none, so
    its Flower node id ("node-<id>"), which keeps joined sites apart."""
    if s.get("site") is not None:
        return str(s["site"])
    return f"node-{s['node']}" if s.get("node") is not None else "unknown"

class Run:
    """Incremental reader for one rounds.jsonl: remembers where it stopped."""

    def __init__(self, path: Path, name: str):
        self.path, self.name = path, name
        self.offset = 0
        self.inode = None
        self.prev_ts = None
        self.last: dict | None = None
        self.last_cost: dict | None = None
        self.totals = {"rounds": 0, "bytes_up": 0, "bytes_down": 0,
                       "provider_usd": 0.0, "customer_usd": 0.0, "nodes_dropped": 0}
        self.resumes = 0
        self.site_rounds: dict[str, int] = {}    # client-rounds: valid replies per site
        self.site_bytes_up: dict[str, int] = {}

    def reset(self):
        self.__init__(self.path, self.name)

    def poll(self, rates: dict | None) -> None:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return
        if self.inode is not None and (st.st_ino != self.inode or st.st_size < self.offset):
            self.reset()                      # file replaced or truncated: start again
        self.inode = st.st_ino
        with self.path.open("rb") as f:
            f.seek(self.offset)
            data = f.read()
        end = data.rfind(b"\n")
        if end < 0:
            return                            # no complete line yet
        self.offset += end + 1
        for line in data[:end].splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            self._add(row, rates)

    def _add(self, row: dict, rates: dict | None) -> None:
        ts = row.get("timestamp")
        if row.get("event") == "resumed":
            self.resumes += 1
        elif "round" in row and row["round"] != 0 and "train_round_seconds" in row:
            cost = row.get("cost")
            if cost is None and rates is not None:
                wall = ts - self.prev_ts if (ts is not None and self.prev_ts is not None) else None
                cost = round_cost(row, rates, wall)
            self.last, self.last_cost = row, cost
            t = self.totals
            t["rounds"] += 1
            t["bytes_up"] += row.get("bytes_up", 0) or 0
            t["bytes_down"] += row.get("bytes_down", 0) or 0
            t["nodes_dropped"] += row.get("nodes_dropped", 0) or 0
            for s in row.get("sites") or []:
                k = site_label(s)
                self.site_rounds[k] = self.site_rounds.get(k, 0) + 1
                sent = s.get("bytes_up") if s.get("bytes_up") is not None else row.get("bytes_per_update", 0) or 0
                self.site_bytes_up[k] = self.site_bytes_up.get(k, 0) + sent
            if cost:
                t["provider_usd"] += cost["provider_usd"]
                t["customer_usd"] += cost["customer_usd"]
        if ts is not None:
            self.prev_ts = ts


def _esc(v: str) -> str:
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render(runs: list[Run]) -> str:
    # Prometheus wants every sample of one metric together, under one HELP and TYPE.
    families: dict[str, tuple[str, str, list[str]]] = {}

    def metric(name, kind, help_, labels, value):
        if value is None:
            return
        lab = ",".join(f'{k}="{_esc(v)}"' for k, v in labels.items())
        families.setdefault(name, (kind, help_, []))[2].append(f"{name}{{{lab}}} {float(value)!r}")

    for r in sorted(runs, key=lambda r: r.name):
        L = {"run": r.name}
        t = r.totals
        metric("fedfleet_rounds_total", "counter", "Training rounds recorded", L, t["rounds"])
        metric("fedfleet_resumes_total", "counter", "Resumes from a checkpoint", L, r.resumes)
        metric("fedfleet_bytes_up_total", "counter", "Bytes sent by sites to the aggregator", L, t["bytes_up"])
        metric("fedfleet_bytes_down_total", "counter", "Bytes sent by the aggregator to sites", L, t["bytes_down"])
        metric("fedfleet_nodes_dropped_total", "counter", "Asked sites that sent no valid reply", L, t["nodes_dropped"])
        metric("fedfleet_client_rounds_total", "counter",
               "Client-rounds: valid site replies summed over rounds", L, sum(r.site_rounds.values()))
        for site, n in sorted(r.site_rounds.items()):
            metric("fedfleet_site_rounds_total", "counter", "Rounds in which this site sent a valid reply",
                   {**L, "site": site}, n)
            metric("fedfleet_site_bytes_up_total", "counter", "Bytes this site sent to the aggregator",
                   {**L, "site": site}, r.site_bytes_up.get(site, 0))
        for side in ("provider", "customer"):
            metric("fedfleet_cost_usd_total", "counter",
                   "Cost at list prices before free tiers and credits", {**L, "side": side}, t[f"{side}_usd"])
        row = r.last
        if not row:
            continue
        metric("fedfleet_round", "gauge", "Latest training round", L, row.get("round"))
        metric("fedfleet_round_timestamp_seconds", "gauge", "When the latest round was written", L, row.get("timestamp"))
        metric("fedfleet_nodes_online", "gauge", "Sites online at the latest round", L, row.get("nodes_online"))
        metric("fedfleet_nodes_enrolled", "gauge", "Sites enrolled: the most seen registered with the SuperLink in this run",
               L, row.get("nodes_registered"))
        metric("fedfleet_nodes_asked", "gauge", "Sites asked in the latest round", L, row.get("nodes_asked"))
        metric("fedfleet_nodes_replied", "gauge", "Sites that replied in the latest round", L, row.get("nodes_replied"))
        metric("fedfleet_round_bytes_up", "gauge", "Bytes up in the latest round", L, row.get("bytes_up"))
        metric("fedfleet_round_bytes_down", "gauge", "Bytes down in the latest round", L, row.get("bytes_down"))
        metric("fedfleet_bytes_per_update", "gauge", "Size of one model update", L, row.get("bytes_per_update"))
        metric("fedfleet_round_seconds", "gauge", "Training exchange time of the latest round", L, row.get("train_round_seconds"))
        metric("fedfleet_global_accuracy", "gauge", "Accuracy on the public test set", L, row.get("global_acc"))
        metric("fedfleet_global_loss", "gauge", "Loss on the public test set", L, row.get("global_loss"))
        dp = row.get("dp") or {}
        metric("fedfleet_dp_epsilon", "gauge", "Privacy spent so far (epsilon at fedfleet_dp_delta)", L, dp.get("epsilon"))
        metric("fedfleet_dp_max_epsilon", "gauge", "Privacy budget: the run stops before epsilon would pass it", L, dp.get("max_epsilon"))
        metric("fedfleet_dp_delta", "gauge", "Delta at which epsilon is reported", L, dp.get("delta") if dp else None)
        metric("fedfleet_dp_noise_multiplier", "gauge", "Gaussian noise multiplier", L, dp.get("noise_multiplier"))
        metric("fedfleet_dp_clip_norm", "gauge", "L2 clipping bound on each site update", L, dp.get("clip_norm"))
        metric("fedfleet_dp_local", "gauge", "1 = local DP (noise at each site, epsilon per site), 0 = central DP",
               L, (1 if dp.get("mode") == "local" else 0) if dp else None)
        clipped = [s.get("clipped") for s in row.get("sites", []) if s.get("clipped") is not None]
        metric("fedfleet_dp_sites_clipped", "gauge", "Sites whose update was clipped in the latest round", L,
               sum(clipped) if clipped else None)
        c = r.last_cost
        if c:
            for side in ("provider", "customer"):
                metric("fedfleet_round_cost_usd", "gauge", "Cost of the latest round at list prices",
                       {**L, "side": side}, c.get(f"{side}_usd"))
            metric("fedfleet_round_wall_seconds", "gauge", "Wall time of the latest round, row to row", L, c.get("wall_seconds"))
        for s in row.get("sites") or []:
            SL = {**L, "site": site_label(s)}
            metric("fedfleet_site_train_seconds", "gauge", "Site training time, latest round", SL, s.get("train_seconds"))
            metric("fedfleet_site_turnaround_seconds", "gauge",
                   "Instruction created to reply created, latest round (two clocks)", SL, s.get("turnaround_seconds"))
    out: list[str] = []
    for name, (kind, help_, lines) in families.items():
        out += [f"# HELP {name} {help_}", f"# TYPE {name} {kind}", *lines]
    return "\n".join(out) + "\n"


def run_name(path: Path) -> str:
    """Folder of the run, relative to home: fedfleet-runs-crash, fedfleet-runs-e9/head-lr0.001-r1."""
    try:
        return str(path.parent.resolve().relative_to(Path.home().resolve()))
    except ValueError:
        return path.parent.name


# Services on the aggregator whose state the alerts watch (fedfleet-alerts.yml).
SERVICES = ("fedfleet-superlink", "fedfleet-control-api", "fedfleet-backup", "cloudflared", "grafana-server",
            "fedfleet-watchdog.timer", "fedfleet-elastic", "fedfleet-state-snapshot.timer")   # a timer is "active" while it is scheduled
ELASTIC_STATE = Path.home() / "fedfleet-elastic" / "state.json"
STATE_SNAPSHOT = Path.home() / "fedfleet-state-backup" / "state_snapshot.json"
PATCH_STATUS = Path("/var/lib/fedfleet/patch-status.json")    # deploy/patching/patch_status.py (15.6)


def snapshot_text(path: Path = STATE_SNAPSHOT, now: float | None = None) -> str:
    """Age of the newest state-database snapshot (deploy/backup/state_snapshot.py) and of its last
    successful check; nothing if no snapshot was ever taken."""
    try:
        st = json.loads(path.read_text())
        taken, checked = float(st["taken"]), float(st["checked"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    now = time.time() if now is None else now
    vals = [
        ("fedfleet_state_snapshot_age_seconds", "seconds since the state database content in the snapshot was taken",
         round(now - taken, 3)),
        ("fedfleet_state_snapshot_checked_age_seconds", "seconds since the snapshot job last ran successfully",
         round(now - checked, 3)),
        ("fedfleet_state_snapshot_bytes", "size of the state database snapshot", float(st.get("size") or 0)),
    ]
    out = []
    for name, help_, v in vals:
        out += [f"# HELP {name} {help_}", f"# TYPE {name} gauge", f"{name} {float(v)!r}"]
    return "\n".join(out) + "\n"


def elastic_text(path: Path = ELASTIC_STATE) -> str:
    """Gauges from the elasticity controller's state (deploy/elastic); nothing if it is absent."""
    try:
        st = json.loads(path.read_text())
    except (OSError, ValueError):
        return ""
    vals = [
        ("fedfleet_elastic_vm_up", "1 if the Azure site VM is running or starting, else 0",
         1.0 if st.get("vm_power") in ("running", "starting") else 0.0),
        ("fedfleet_elastic_started_by_controller", "1 if the controller started the VM (and will stop it)",
         1.0 if st.get("started_by_controller") else 0.0),
        ("fedfleet_elastic_queue_length", "runs waiting for sites", float(st.get("queue_length") or 0)),
        ("fedfleet_elastic_site_not_joined", "1 if the controller's VM is up but its site never registered",
         1.0 if st.get("site_not_joined") else 0.0),
        ("fedfleet_elastic_vm_minutes_today", "minutes the VM has run in the current UTC day",
         float(st.get("vm_minutes_today") or 0)),
        ("fedfleet_elastic_budget_minutes_per_day", "the controller's daily VM budget in minutes",
         float(st.get("budget_minutes_per_day") or 0)),
        ("fedfleet_elastic_vm_cost_today_usd", "VM minutes today at the B2s list price",
         float(st.get("vm_cost_today") or 0)),
    ]
    out = []
    for name, help_, v in vals:
        out += [f"# HELP {name} {help_}", f"# TYPE {name} gauge", f"{name} {v!r}"]
    return "\n".join(out) + "\n"


def services_text(services=SERVICES, run=subprocess.run) -> str:
    """fedfleet_service_up{service} = 1 if systemd reports the unit active, else 0.

    `systemctl is-active` needs no privileges. If systemctl itself cannot run (not a systemd
    host, as in tests), nothing is reported rather than a false 0."""
    lines = []
    for svc in services:
        try:
            r = run(["systemctl", "is-active", svc], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return ""
        lines.append(f'fedfleet_service_up{{service="{_esc(svc)}"}} {1.0 if r.stdout.strip() == "active" else 0.0!r}')
    head = ["# HELP fedfleet_service_up 1 if the systemd unit is active on the aggregator, else 0",
            "# TYPE fedfleet_service_up gauge"]
    return "\n".join(head + lines) + "\n"


def patch_text(path: Path = PATCH_STATUS, now: float | None = None) -> str:
    """What patching has left to do on the aggregator (task 15.6), from the hourly status file;
    nothing if the file is absent. Services still running old library code are listed one by
    one, because needrestart no longer restarts FedFleet's own units by itself."""
    try:
        st = json.loads(path.read_text())
        checked = float(st["checked"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""
    now = time.time() if now is None else now
    pending = [str(x) for x in st.get("restart_pending") or []]
    out = []

    def gauge(name, help_, value, labels=""):
        if not any(line == f"# TYPE {name} gauge" for line in out):
            out.extend([f"# HELP {name} {help_}", f"# TYPE {name} gauge"])
        out.append(f"{name}{labels} {float(value)!r}")

    gauge("fedfleet_host_patch_status_age_seconds", "seconds since the patch status was last checked",
          round(now - checked, 3))
    gauge("fedfleet_host_reboot_required", "1 if installed updates (usually a kernel) wait for a reboot",
          1.0 if st.get("reboot_required") else 0.0)
    gauge("fedfleet_host_restart_pending", "services still running code from before a library upgrade",
          len(pending))
    for svc in pending:
        gauge("fedfleet_host_service_restart_pending", "1 for each service waiting for a restart after an upgrade",
              1.0, f'{{service="{_esc(svc)}"}}')
    if st.get("security_updates") is not None:
        gauge("fedfleet_host_security_updates_pending", "security updates not yet installed",
              float(st["security_updates"]))
    return "\n".join(out) + "\n"


DEMAND_MAX_AGE_S = 120    # the controller writes its state every 20 s; older means it has stopped


def demand(path: Path = ELASTIC_STATE, now: float | None = None) -> tuple[int, dict]:
    """KEDA's demand signal for the cluster's site 2 (task 8.2), served as /demand.json.

    The elasticity controller owns the Azure VM: it starts it for queued work and deallocates it
    when idle. Site 2's pod lives on that VM, so it is wanted exactly while the VM is running or
    starting: {"wanted": 1}, else {"wanted": 0}, and KEDA scales the pod to match. If the
    controller's state is missing or stale, the answer is 503, on which KEDA keeps the current
    replica count rather than guessing."""
    now = time.time() if now is None else now
    try:
        st = json.loads(path.read_text())
        age = now - float(st["last_tick"])
    except (OSError, ValueError, KeyError, TypeError):
        return 503, {"error": "no elasticity controller state"}
    if age > DEMAND_MAX_AGE_S:
        return 503, {"error": f"elasticity controller state is {round(age)} s old"}
    power = str(st.get("vm_power") or "unknown")
    return 200, {"wanted": 1 if power in ("running", "starting") else 0, "vm_power": power,
                 "queue_length": int(st.get("queue_length") or 0), "age_s": round(age, 1)}


def cert_text(addr: tuple[str, int] | None, now: float | None = None, run=subprocess.run) -> str:
    """Expiry of the certificate the cluster's SuperLink is serving (task 2.7).

    cert-manager renews the certificate 10 days before it expires, but the SuperLink reads it only
    at start-up, so the served certificate keeps counting down until the next restart. The
    certificate is read from the handshake without checking it, and its end date is parsed by
    openssl (the exporter runs on the system Python, without the cryptography package). Nothing
    is reported if the address is not set or the SuperLink cannot be reached."""
    if addr is None:
        return ""
    try:
        pem = ssl.get_server_certificate(addr, timeout=5)
        r = run(["openssl", "x509", "-noout", "-enddate"], input=pem, capture_output=True, text=True, timeout=5)
        end = ssl.cert_time_to_seconds(r.stdout.strip().split("=", 1)[1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return ""
    now = time.time() if now is None else now
    return ("# HELP fedfleet_cluster_superlink_cert_expiry_timestamp_seconds end of validity of the certificate "
            "the cluster SuperLink serves\n"
            "# TYPE fedfleet_cluster_superlink_cert_expiry_timestamp_seconds gauge\n"
            f"fedfleet_cluster_superlink_cert_expiry_timestamp_seconds {float(end)!r}\n"
            "# HELP fedfleet_cluster_superlink_cert_days_left days until that certificate expires\n"
            "# TYPE fedfleet_cluster_superlink_cert_days_left gauge\n"
            f"fedfleet_cluster_superlink_cert_days_left {round((end - now) / 86400, 3)!r}\n")


class Collector:
    def __init__(self, patterns: list[str], rates: dict | None, cert_addr: tuple[str, int] | None = None):
        self.patterns, self.rates, self.cert_addr = patterns, rates, cert_addr
        self.runs: dict[str, Run] = {}
        self.lock = threading.Lock()

    def scrape(self) -> str:
        with self.lock:
            for pat in self.patterns:
                for p in glob.glob(os.path.expanduser(pat)):
                    path = Path(p)
                    key = str(path.resolve())
                    if key not in self.runs:
                        self.runs[key] = Run(path, run_name(path))
            for r in self.runs.values():
                r.poll(self.rates)
            return (render(list(self.runs.values())) + services_text() + elastic_text() + snapshot_text()
                    + patch_text() + cert_text(self.cert_addr))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--listen", default="127.0.0.1:9101", help="host:port; on the VM use the Tailscale address")
    p.add_argument("--glob", action="append", help="rounds.jsonl pattern (repeatable)")
    p.add_argument("--rates", default=str(Path(__file__).resolve().parent.parent / "rates.toml"))
    p.add_argument("--cluster-superlink", help="host:port of the cluster SuperLink, to report its certificate expiry")
    a = p.parse_args()
    rates = load_rates(a.rates) if Path(a.rates).exists() else None
    cert_addr = None
    if a.cluster_superlink:
        h, prt = a.cluster_superlink.rsplit(":", 1)
        cert_addr = (h, int(prt))
    col = Collector(a.glob or DEFAULT_GLOBS, rates, cert_addr)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/demand.json":       # 8.2: read by KEDA from the cluster (pod network)
                code, doc = demand()
                body = (json.dumps(doc) + "\n").encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path != "/metrics":
                self.send_error(404)
                return
            body = col.scrape().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    host, port = a.listen.rsplit(":", 1)
    print(f"fedfleet exporter on http://{host}:{port}/metrics, rate card: {'yes' if rates else 'no'}", flush=True)
    ThreadingHTTPServer((host, int(port)), Handler).serve_forever()


if __name__ == "__main__":
    main()
