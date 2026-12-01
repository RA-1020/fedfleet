#!/usr/bin/env python3
"""Load generator (task 8.4): many sites against one aggregator, measured step by step.

Two engines, both with the project's own ServerApp and ClientApp and the same run config:

  --engine processes (default): for each client count in --clients it starts, on this machine, a
  throwaway insecure SuperLink and that many real SuperNode processes (the same flower-superlink / flower-supernode / flwr run as the
live system, synthetic data unless --data-path is given), runs --rounds rounds with every site
required, and records per round: time, replies, bytes up and down; per step: time until all sites
were online, and the peak memory and CPU of the aggregator and of all sites together. Each step is
torn down before the next. Nothing here touches ~/.flwr, ~/fedfleet-runs or the live system; the
ports default to 9392 (fleet) and 8300 (control), and the sites' local ports to 9400 and up, so a
running live site on this machine (9094, 9095) is not disturbed. Each real site peaks at about
1.1 GB (its ClientApp process loads PyTorch and the model; measured 1 Dec 2026), so a 16 GB
laptop holds about 10.

  --engine sim: Flower's Simulation Engine (Ray) runs the same apps with that many virtual sites
  inside one process pool, so 100 sites fit on a laptop (100 sites, 2 rounds: 31 s and about
  1.5 GB on a 2-CPU test machine, 1 Dec 2026). The aggregator logic, the strategy and the bytes
  per update are the real ones; the network, the TLS handshakes and per-site processes are not.
  Memory is measured machine-wide, above the level just before the step.

Partitions: num-partitions is the site count, so the same data is split across more sites as the
count grows (fixed total data). Every site is required in every round (min-nodes = count).

    scripts/loadgen.py --clients 3,10,30 --rounds 3 --tag mac-a
    scripts/loadgen.py --engine sim --clients 10,30,100 --rounds 3 --tag sim-a
    scripts/loadgen.py report --tag mac-a

Results: logs/loadgen-<tag>.json. Before each step the memory needed is projected from the step
before (peak memory per site x the next count); a step that would pass --mem-limit (default 75%)
of this machine's memory is skipped, and so are the larger ones after it.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def say(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def total_mem_mb() -> float:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**20


def process_table() -> dict[int, tuple[int, float, float]]:
    """pid -> (ppid, rss MB, %cpu), from ps, which works the same on macOS and Linux."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,rss=,pcpu="], capture_output=True, text=True).stdout
    table = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 4:
            try:
                table[int(parts[0])] = (int(parts[1]), int(parts[2]) / 1024, float(parts[3]))
            except ValueError:
                pass
    return table


def tree(table: dict, root: int) -> tuple[float, float]:
    """RSS (MB) and %CPU of a process and all its descendants."""
    kids: dict[int, list[int]] = {}
    for pid, (ppid, _, _) in table.items():
        kids.setdefault(ppid, []).append(pid)
    rss = cpu = 0.0
    stack = [root]
    while stack:
        pid = stack.pop()
        if pid in table:
            rss += table[pid][1]
            cpu += table[pid][2]
        stack.extend(kids.get(pid, []))
    return rss, cpu


class Sampler(threading.Thread):
    """Peak memory and CPU of the aggregator tree and of all site trees together."""

    def __init__(self, link_pid: int, site_pids: list[int], interval: float):
        super().__init__(daemon=True)
        self.link_pid, self.site_pids, self.interval = link_pid, site_pids, interval
        self.peak = {"link_mb": 0.0, "link_cpu": 0.0, "sites_mb": 0.0, "sites_cpu": 0.0, "site_max_mb": 0.0}
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.is_set():
            table = process_table()
            link = tree(table, self.link_pid)
            sites = [tree(table, p) for p in self.site_pids]
            p = self.peak
            p["link_mb"] = max(p["link_mb"], link[0])
            p["link_cpu"] = max(p["link_cpu"], link[1])
            p["sites_mb"] = max(p["sites_mb"], sum(s[0] for s in sites))
            p["sites_cpu"] = max(p["sites_cpu"], sum(s[1] for s in sites))
            p["site_max_mb"] = max([p["site_max_mb"]] + [s[0] for s in sites])
            self.stop.wait(self.interval)


def used_mem_mb() -> float:
    """Memory in use on the whole machine: Linux MemTotal - MemAvailable; macOS active + wired +
    compressed pages (vm_stat)."""
    try:
        with open("/proc/meminfo") as f:
            m = {line.split(":")[0]: int(line.split()[1]) for line in f}
        return (m["MemTotal"] - m["MemAvailable"]) / 1024
    except FileNotFoundError:
        out = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
        page = 16384 if "page size of 16384" in out else 4096
        pages = 0
        for line in out.splitlines():
            if line.startswith(("Pages active", "Pages wired down", "Pages occupied by compressor")):
                pages += int(line.split(":")[1].strip().rstrip("."))
        return pages * page / 2**20


class MachineSampler(threading.Thread):
    def __init__(self, interval: float):
        super().__init__(daemon=True)
        self.base, self.interval, self.top = used_mem_mb(), interval, 0.0
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.is_set():
            self.top = max(self.top, used_mem_mb())
            self.stop.wait(self.interval)


SIM_PROCESSES = ("flower-superlink", "flower-superexec", "flwr-simulation", "ray::", "raylet", "gcs_server")


def stop_new_processes(before: set[int]) -> None:
    """Stop the simulation processes that appeared during a step: SIGTERM, up to 10 s, then SIGKILL."""
    def leftovers() -> list[int]:
        out = subprocess.run(["ps", "-A", "-o", "pid=,command="], capture_output=True, text=True).stdout
        pids = []
        for line in out.splitlines():
            pid_s, _, cmd = line.strip().partition(" ")
            if pid_s.isdigit() and int(pid_s) not in before and int(pid_s) != os.getpid() \
                    and "<defunct>" not in cmd and any(k in cmd for k in SIM_PROCESSES):
                pids.append(int(pid_s))
        return pids
    for sig, wait in ((signal.SIGTERM, 10), (signal.SIGKILL, 3)):
        pids = leftovers()
        for pid in pids:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        deadline = time.time() + wait
        while pids and time.time() < deadline:
            time.sleep(0.5)
            pids = leftovers()
        if not pids:
            return
    say(f"!! could not stop processes {leftovers()}")


def step_sim(n: int, a: argparse.Namespace) -> dict:
    """One step on Flower's Simulation Engine; the local simulation SuperLink that flwr starts for
    it (and anything else that appeared during the step) is stopped afterwards."""
    work = Path(tempfile.mkdtemp(prefix=f"loadgen-sim-{n}-"))
    env = dict(os.environ, FLWR_HOME=str(work / "flwr"), FLWR_DISABLE_RUNTIME_DEPENDENCY_INSTALLATION="1")
    (work / "flwr").mkdir()
    sim_cfg = f"[superlink.sim]\noptions.num-supernodes = {n}\n"
    if a.sim_cpus:
        sim_cfg += f"options.backend.client-resources.num-cpus = {a.sim_cpus}\n"
    (work / "flwr" / "config.toml").write_text(sim_cfg)
    before = set(process_table())
    result: dict = {"clients": n, "rounds_requested": a.rounds, "engine": "sim"}
    sampler = MachineSampler(a.sample_interval)
    sampler.start()
    t0 = time.time()
    try:
        cfg = (f"num-server-rounds={a.rounds} min-nodes={n} round-timeout={a.round_timeout} "
               f"metrics-dir='{work / 'runs'}' data-path='{a.data_path}' backbone-path='{a.backbone_path}' {a.extra}").strip()
        out = subprocess.run(["flwr", "run", ".", "sim", "--run-config", cfg, "--stream"], env=env, cwd=ROOT,
                             capture_output=True, text=True, timeout=a.run_timeout)
        (work / "flwr-run.log").write_text(out.stdout + out.stderr)
        result["run_status"] = "finished" if out.returncode == 0 else f"exit {out.returncode}"
    except subprocess.TimeoutExpired:
        result["run_status"] = f"timed out after {a.run_timeout} s"
    finally:
        result["run_seconds"] = round(time.time() - t0, 1)
        sampler.stop.set()
        sampler.join(5)
        result["peak"] = {"machine_mb_over_base": round(sampler.top - sampler.base, 1)}
        stop_new_processes(before)
    rounds = []
    rows = work / "runs" / "rounds.jsonl"
    for line in rows.read_text().splitlines() if rows.exists() else []:
        r = json.loads(line)
        if "train_round_seconds" in r:
            rounds.append({k: r.get(k) for k in ("round", "train_round_seconds", "nodes_asked",
                                                  "nodes_replied", "bytes_up", "bytes_down", "global_acc")})
    result["rounds"] = rounds
    if not rounds:
        result["error"] = (work / "flwr-run.log").read_text()[-2000:] if (work / "flwr-run.log").exists() else "no rounds"
    if a.keep:
        result["work"] = str(work)
    else:
        shutil.rmtree(work, ignore_errors=True)
    return result


def flwr(env: dict, *args: str, timeout: float = 120) -> str:
    return subprocess.run(["flwr", *args], env=env, capture_output=True, text=True, timeout=timeout,
                          cwd=ROOT).stdout


def online(env: dict) -> int:
    try:
        nodes = json.loads(flwr(env, "supernode", "ls", "loadgen", "--format", "json", timeout=30)).get("nodes", [])
    except (json.JSONDecodeError, subprocess.TimeoutExpired):
        return 0
    return sum(1 for n in nodes if str(n.get("status", "")).lower() == "online")


def step(n: int, a: argparse.Namespace) -> dict:
    work = Path(tempfile.mkdtemp(prefix=f"loadgen-{n}-"))
    env = dict(os.environ, FLWR_HOME=str(work / "flwr"), FLWR_DISABLE_RUNTIME_DEPENDENCY_INSTALLATION="1")
    (work / "flwr").mkdir()
    (work / "logs").mkdir()
    (work / "flwr" / "config.toml").write_text(
        f'[superlink.loadgen]\naddress = "127.0.0.1:{a.control_port}"\ninsecure = true\n')
    procs: list[subprocess.Popen] = []

    def start(cmd: list[str], log: str, extra_env: dict | None = None) -> subprocess.Popen:
        p = subprocess.Popen(cmd, cwd=work, env=dict(env, **(extra_env or {})), stdin=subprocess.DEVNULL,
                             stdout=open(work / "logs" / log, "w"), stderr=subprocess.STDOUT,
                             start_new_session=True)
        procs.append(p)
        return p

    result: dict = {"clients": n, "rounds_requested": a.rounds}
    sampler = None
    try:
        link = start(["flower-superlink", "--insecure", "--fleet-api-address", f"127.0.0.1:{a.fleet_port}",
                      "--port", str(a.control_port)], "superlink.log")
        time.sleep(3)
        t0 = time.time()
        sites = [start(["flower-supernode", "--insecure", "--superlink", f"127.0.0.1:{a.fleet_port}",
                        "--node-config", f"partition-id={i} num-partitions={n}", "--port", str(a.site_port + i)],
                       f"site-{i}.log", {"FLWR_HOME": str(work / f"site-{i}")}) for i in range(n)]
        sampler = Sampler(link.pid, [s.pid for s in sites], a.sample_interval)
        sampler.start()
        while online(env) < n:
            if time.time() - t0 > a.online_timeout:
                raise RuntimeError(f"only {online(env)} of {n} sites online after {a.online_timeout} s")
            time.sleep(2)
        result["online_seconds"] = round(time.time() - t0, 1)
        say(f"   {n} sites online after {result['online_seconds']} s")

        cfg = (f"num-server-rounds={a.rounds} min-nodes={n} round-timeout={a.round_timeout} "
               f"metrics-dir='{work / 'runs'}' data-path='{a.data_path}' backbone-path='{a.backbone_path}' {a.extra}").strip()
        out = flwr(env, "run", ".", "loadgen", "--run-config", cfg)
        run_id = next((w for line in out.splitlines() if "Successfully started run" in line
                       for w in line.split() if w.isdigit()), None)
        if not run_id:
            raise RuntimeError("flwr run did not start a run:\n" + out[-2000:])
        t_run = time.time()
        status = ""
        while time.time() - t_run < a.run_timeout:
            try:
                r = json.loads(flwr(env, "ls", "loadgen", "--run-id", run_id, "--format", "json", timeout=30))["runs"][0]
                status = f'{r["status"]} {r.get("status-details", "")}'.strip()
            except (json.JSONDecodeError, KeyError, IndexError, subprocess.TimeoutExpired):
                status = "unknown"
            if status.startswith("finished"):
                break
            time.sleep(3)
        result["run_status"] = status
        result["run_seconds"] = round(time.time() - t_run, 1)

        rounds = []
        rows = work / "runs" / "rounds.jsonl"
        for line in rows.read_text().splitlines() if rows.exists() else []:
            r = json.loads(line)
            if "train_round_seconds" in r:
                rounds.append({k: r.get(k) for k in ("round", "train_round_seconds", "nodes_asked",
                                                      "nodes_replied", "bytes_up", "bytes_down", "global_acc")})
        result["rounds"] = rounds
    except Exception as e:                       # one failed step is recorded, the ramp goes on
        result["error"] = str(e)[:2000]
        say(f"!! step {n}: {result['error'].splitlines()[0]}")
    finally:
        if sampler:
            sampler.stop.set()
            sampler.join(5)
            result["peak"] = {k: round(v, 1) for k, v in sampler.peak.items()}
        # macOS answers EPERM (not ESRCH) for a group that has only zombies left, so any OSError
        # here means there is nothing left to stop in that group.
        for p in procs:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except OSError:
                pass
        deadline = time.time() + 10
        while time.time() < deadline and any(p.poll() is None for p in procs):
            time.sleep(0.5)
        for p in procs:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                say(f"!! process {p.pid} did not stop")
        if a.keep:
            result["work"] = str(work)
        else:
            shutil.rmtree(work, ignore_errors=True)
    return result


def table(results: list[dict]) -> None:
    if results and results[0].get("engine") == "sim":
        print(f"\n{'sites':>5} {'run s':>7} {'round s (each)':28s} {'replies':>15} {'up KB/round':>11} "
              f"{'MB over base':>12}  accuracy by round  status")
        for r in results:
            rounds = r.get("rounds", [])
            secs = " ".join(f"{x['train_round_seconds']:.1f}" for x in rounds) or "-"
            rep = " ".join(f"{x['nodes_replied']}" for x in rounds) or "-"
            up = (sum(x["bytes_up"] or 0 for x in rounds) / len(rounds) / 1024) if rounds else 0
            acc = " ".join(f"{x['global_acc']:.5g}" for x in rounds if x.get("global_acc") is not None) or "-"
            print(f"{r['clients']:>5} {r.get('run_seconds', 0):>7} {secs:28s} {rep:>15} {up:>11.1f} "
                  f"{r.get('peak', {}).get('machine_mb_over_base', 0):>12.0f}  {acc}  {r.get('run_status', '')}")
        return
    print(f"\n{'sites':>5} {'online s':>8} {'round s (each)':28s} {'replies':>9} {'up KB/round':>11} "
          f"{'agg MB':>7} {'agg CPU%':>8} {'sites MB':>9} {'MB/site':>8}  status")
    for r in results:
        rounds = r.get("rounds", [])
        secs = " ".join(f"{x['train_round_seconds']:.1f}" for x in rounds) or "-"
        rep = " ".join(f"{x['nodes_replied']}" for x in rounds) or "-"
        up = (sum(x["bytes_up"] or 0 for x in rounds) / len(rounds) / 1024) if rounds else 0
        pk = r.get("peak", {})
        n = r["clients"]
        print(f"{n:>5} {r.get('online_seconds', '-'):>8} {secs:28s} {rep:>9} {up:>11.1f} "
              f"{pk.get('link_mb', 0):>7.0f} {pk.get('link_cpu', 0):>8.0f} {pk.get('sites_mb', 0):>9.0f} "
              f"{pk.get('sites_mb', 0) / n:>8.0f}  {r.get('run_status') or r.get('error', '')[:40]}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", nargs="?", default="ramp", choices=["ramp", "report"])
    p.add_argument("--engine", choices=["processes", "sim"], default="processes")
    p.add_argument("--clients", default="3,10", help="comma-separated site counts, smallest first")
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--tag", default="a")
    p.add_argument("--data-path", default="", help="empty = synthetic data")
    p.add_argument("--backbone-path", default="", help="empty = seeded random backbone")
    p.add_argument("--extra", default="", help="more run config, e.g. \"lr=0.0005 head-only=false\"")
    p.add_argument("--sim-cpus", type=int, default=0, help="sim: CPUs per virtual site (fewer sites at once, less memory)")
    p.add_argument("--round-timeout", type=float, default=600.0)
    p.add_argument("--run-timeout", type=float, default=3600.0)
    p.add_argument("--online-timeout", type=float, default=300.0)
    p.add_argument("--mem-limit", type=float, default=0.75, help="share of this machine's memory a step may use")
    p.add_argument("--fleet-port", type=int, default=9392)
    p.add_argument("--control-port", type=int, default=8300)
    p.add_argument("--site-port", type=int, default=9400)
    p.add_argument("--sample-interval", type=float, default=1.0)
    p.add_argument("--keep", action="store_true", help="keep each step's folder (logs) for inspection")
    a = p.parse_args()
    a.data_path = os.path.expanduser(a.data_path) if a.data_path else ""
    a.backbone_path = os.path.expanduser(a.backbone_path) if a.backbone_path else ""
    for path in (a.data_path, a.backbone_path):
        if path and not os.path.exists(path):
            sys.exit(f"not found: {path}")
    out = ROOT / "logs" / f"loadgen-{a.tag}.json"

    if a.command == "report":
        table(json.loads(out.read_text())["steps"])
        return
    counts = sorted({int(c) for c in a.clients.split(",") if c.strip()})
    if not counts or counts[0] < 1 or counts[-1] > 200:
        sys.exit("--clients: 1 to 200 sites per step")
    if out.exists():
        sys.exit(f"{out} exists; pick another --tag")
    for tool in ("flower-superlink", "flower-supernode", "flwr"):
        if not shutil.which(tool):
            sys.exit(f"{tool} not on PATH (activate the project's virtual environment)")
    out.parent.mkdir(exist_ok=True)
    mem = total_mem_mb()
    doc = {"tag": a.tag, "engine": a.engine, "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "host_mem_mb": round(mem),
           "cpus": os.cpu_count(), "rounds": a.rounds, "data": a.data_path or "synthetic",
           "backbone": a.backbone_path or "seeded random", "extra": a.extra, "sim_cpus": a.sim_cpus, "steps": []}
    per_site = None
    for n in counts:
        if a.engine == "processes" and per_site and per_site * n > a.mem_limit * mem:
            say(f"skipping {n} sites and above: about {per_site * n / 1024:.1f} GB needed, "
                f"limit {a.mem_limit * mem / 1024:.1f} GB of {mem / 1024:.1f} GB")
            break
        say(f"== {n} sites, {a.rounds} rounds")
        r = step(n, a) if a.engine == "processes" else step_sim(n, a)
        doc["steps"].append(r)
        out.write_text(json.dumps(doc, indent=2))
        if r.get("peak", {}).get("sites_mb"):
            per_site = max(per_site or 0, r["peak"]["sites_mb"] / n)
    table(doc["steps"])
    say(f"saved {out}")


if __name__ == "__main__":
    main()
