#!/usr/bin/env python3
"""Experiment E6 on the live federation: what each capacity strategy costs and how long runs wait
(tasks 14.6 and 8.6). Run from the Mac, in ~/fedfleet with the venv active, under caffeinate:

    caffeinate -i python3 scripts/e6_run.py always-on --tag a
    caffeinate -i python3 scripts/e6_run.py lag       --tag a
    caffeinate -i python3 scripts/e6_run.py lead      --tag a
    python3 scripts/e6_run.py report --tag a          # the comparison table of the three

Overnight, unattended, both patterns: caffeinate -i -s scripts/e6_overnight.sh (see that script).

Each strategy gets the same demand: --requests run requests (default 4), one every --interval s
(default 600, "steady"), each a plain --rounds-round run (default 3) with all 3 sites, sent through
the gateway with wait_for_sites, so a request made while the Azure site is down is queued and the
elasticity controller starts the VM for it.

--pattern spike groups the requests into bursts instead: --burst requests (default 3) --gap s apart
(default 240, longer than a run plus its start, so runs never overlap), the bursts --interval s
apart (e.g. --requests 6 --interval 1200: two bursts of three). Bursty demand is where lag should
pay its cold start once per burst rather than once per request.

  always-on  the VM is started first and held (scripts/cloud_up.sh): the static-maximum baseline.
  lag        the VM starts deallocated; the controller starts it when a run is queued and
             deallocates it after --idle s (default 120) without work.
  lead       as lag, plus the schedule: the controller starts the VM --lead s (default 120)
             before each scheduled request, so the request finds the site online.

Measured for each request: time from request to run start (from the control API's
active_run.json), whether that exceeded --deadline s (default 60), rounds and final accuracy.
For the strategy: VM minutes inside the same window (from --lead s before the first request to
--tail s after the last, default 600), from the controller's vm_power events, and their list-price cost.
Results: logs/e6-<strategy>-<tag>.json; `report` prints the table.

The Mac sites must stay up the whole time (they are not elastic); keep the Mac awake and on the
same network. The controller's budget is raised to 360 min a UTC day for the experiment
(strategy.json; it counts every VM minute of the day, whoever started the VM), and the strategy
files are removed at the end. If too little of today's budget is left for a lag or lead window,
the driver deallocates the VM and waits for the next UTC day (05:00 in Pakistan) before starting.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _gateway_auth import gateway_headers  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
GATEWAY = os.environ.get("GATEWAY", "https://fedfleet-gateway.fedfleet-ra.workers.dev")
TOKEN_FILE = Path(os.environ.get("TOKEN_FILE", str(Path.home() / ".fedfleet-api-token")))
AGG = os.environ.get("AGG", "fedfleet-agg")
RG = os.environ.get("AZ_RESOURCE_GROUP", "fedfleet-rg")
VM = os.environ.get("AZ_VM", "fedfleet-site2")
RATE_PER_HOUR = 0.0448                     # B2s list price, deploy/rates.toml
ELASTIC = "~/fedfleet-elastic"
BUDGET_MIN = 360                           # the controller's ceiling for strategy.json


def request_times(t_first: float, pattern: str, requests: int, interval: float,
                  burst: int = 3, gap: float = 240) -> list[float]:
    """Request times: steady = one every interval; spike = bursts of `burst`, `gap` s apart inside
    a burst, bursts `interval` s apart (burst start to burst start)."""
    if pattern == "steady":
        return [round(t_first + i * interval, 3) for i in range(requests)]
    return [round(t_first + (i // burst) * interval + (i % burst) * gap, 3) for i in range(requests)]


def say(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def sh(cmd: list[str], check: bool = True, quiet: bool = False) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
    if check and r.returncode != 0:
        raise SystemExit(f"failed: {' '.join(cmd[:3])}...\n{r.stdout[-800:]}{r.stderr[-800:]}")
    if not quiet and r.stdout.strip():
        for line in r.stdout.strip().splitlines():
            print("   " + line)
    return r.stdout


def agg(script: str, check: bool = True) -> str:
    return sh(["ssh", "-o", "ConnectTimeout=20", f"ubuntu@{AGG}", script], check=check, quiet=True)


def online_sites() -> int:
    out = agg("cd ~ && ~/fedfleet/.venv/bin/flwr supernode ls fedfleet-vm --format json 2>/dev/null", check=False)
    try:
        return sum(1 for n in json.loads(out).get("nodes", []) if n.get("status") == "online")
    except (json.JSONDecodeError, AttributeError):
        return -1


def post_run(body: dict) -> tuple[int, dict]:
    req = urllib.request.Request(f"{GATEWAY}/runs", data=json.dumps(body).encode(), method="POST", headers={
        **gateway_headers(TOKEN_FILE), "content-type": "application/json",
        "User-Agent": "fedfleet-e6/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=150) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, {"detail": e.read().decode()[:300]}


def vm_power() -> str:
    return sh(["az", "vm", "get-instance-view", "-g", RG, "-n", VM, "--query",
               "instanceView.statuses[1].displayStatus", "-o", "tsv"], quiet=True).strip()


def run_info(name: str) -> dict:
    out = agg(f"""python3 - <<'PY'
import json, pathlib
d = pathlib.Path.home() / "fedfleet-runs-{name}"
info = {{}}
try:
    info["started"] = json.loads((d / "active_run.json").read_text())["started"]
except Exception:
    pass
rows = []
try:
    rows = [json.loads(l) for l in (d / "rounds.jsonl").read_text().splitlines() if l.strip()]
except Exception:
    pass
tr = [r for r in rows if "train_round_seconds" in r]
info["rounds"] = len(tr)
if tr:
    info["final_acc"] = tr[-1].get("global_acc")
    info["last_ts"] = tr[-1].get("timestamp")
print(json.dumps(info))
PY""", check=False)
    try:
        return json.loads(out.strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        return {}


def vm_minutes(events: list[dict], t0: float, t1: float) -> float:
    """Minutes the VM was starting or running inside [t0, t1], from vm_power events."""
    up_states = ("starting", "running")
    state, since, total = None, None, 0.0
    for e in sorted((e for e in events if e.get("event") == "vm_power"), key=lambda e: e["t"]):
        if e["t"] <= t0:
            state = e["power"]
            continue
        if e["t"] >= t1:
            break
        if state in up_states:
            total += e["t"] - max(since if since is not None else t0, t0)
        state, since = e["power"], e["t"]
    if state in up_states:
        total += t1 - max(since if since is not None else t0, t0)
    return round(total / 60, 2)


def experiment(a: argparse.Namespace) -> None:
    strategy, tag = a.strategy, a.tag
    gateway_headers(TOKEN_FILE)                   # stops here if there are no gateway credentials
    out = ROOT / "logs" / f"e6-{strategy}-{tag}.json"
    out.parent.mkdir(exist_ok=True)
    if out.exists():
        raise SystemExit(f"{out} exists; use another --tag")
    say(f"E6 {strategy} (tag {tag}): {a.requests} requests every {a.interval} s, {a.rounds} rounds each")

    # Setup: same idle time and budget for all, strategy files from any earlier run removed.
    agg(f"mkdir -p {ELASTIC} && rm -f {ELASTIC}/schedule.json && "
        f"echo '{json.dumps({'idle_s': a.idle, 'budget_min': BUDGET_MIN})}' > {ELASTIC}/strategy.json")
    if strategy == "always-on":
        say("starting the VM and the sites, held for the whole experiment (cloud_up.sh)")
        sh(["scripts/cloud_up.sh"])
        need = 3
    else:
        agg(f"rm -f {ELASTIC}/hold")
        if vm_power() != "VM deallocated":
            say("deallocating the Azure VM so the strategy starts cold")
            sh(["az", "vm", "deallocate", "-g", RG, "-n", VM, "--output", "none"])
        wait_for_budget(a)
        say("restarting the Mac sites (sites 0 and 1)")
        sh(["scripts/run_sites.sh", AGG, "2", "3"])
        need = 2
    for _ in range(40):
        n = online_sites()
        if n >= need:
            break
        time.sleep(5)
    else:
        raise SystemExit(f"only {n} sites online after 200 s; need {need}")
    say(f"{n} sites online; VM: {vm_power()}")

    t_first = time.time() + a.first
    times = request_times(t_first, a.pattern, a.requests, a.interval, a.burst, a.gap)
    if strategy == "lead":
        agg(f"echo '{json.dumps({'lead_s': a.lead, 'at': times})}' > {ELASTIC}/schedule.json")
    window = (times[0] - a.lead, times[-1] + a.tail)
    say(f"first request at {time.strftime('%H:%M:%S', time.localtime(times[0]))}, window ends "
        f"{time.strftime('%H:%M:%S', time.localtime(window[1]))}")

    reqs = []
    for i, t in enumerate(times):
        time.sleep(max(0.0, t - time.time()))
        name = f"e6-{strategy}-{tag}-{i + 1}"
        t_req = time.time()
        code, ans = post_run({"name": name, "rounds": a.rounds, "min_nodes": 3, "round_timeout": 120,
                              "auto_resume": False, "wait_for_sites": True})
        state = "queued" if ans.get("queued") else ("started" if code == 202 else f"refused {code}")
        say(f"request {i + 1}/{a.requests} {name}: {state} {ans.get('detail', '')}")
        reqs.append({"name": name, "t_request": round(t_req, 3), "answer": state, "code": code})

    # Wait for every run to finish (or give up), and for the window to close.
    deadline = max(window[1], time.time()) + 900
    while time.time() < deadline:
        infos = [run_info(r["name"]) for r in reqs]
        if all(i.get("rounds", 0) >= a.rounds for i in infos) and time.time() >= window[1]:
            break
        time.sleep(20)
    infos = [run_info(r["name"]) for r in reqs]
    events = [json.loads(l) for l in agg(f"cat {ELASTIC}/events.jsonl", check=False).splitlines() if l.strip()]
    events = [e for e in events if window[0] - 3600 <= e.get("t", 0) <= time.time()]
    agg(f"rm -f {ELASTIC}/schedule.json {ELASTIC}/strategy.json")

    for r, i in zip(reqs, infos):
        r.update(i)
        if "started" in i:
            r["wait_s"] = round(i["started"] - r["t_request"], 1)
            r["missed_deadline"] = r["wait_s"] > a.deadline
    minutes = vm_minutes(events, *window)
    result = {"strategy": strategy, "tag": tag, "pattern": a.pattern,
              "burst": a.burst if a.pattern == "spike" else 1, "gap_s": a.gap if a.pattern == "spike" else 0,
              "tail_s": a.tail, "interval_s": a.interval, "rounds": a.rounds,
              "idle_s": a.idle, "lead_s": a.lead if strategy == "lead" else 0, "deadline_s": a.deadline,
              "window": [round(window[0], 3), round(window[1], 3)],
              "window_min": round((window[1] - window[0]) / 60, 2), "vm_minutes": minutes,
              "vm_cost_usd": round(minutes / 60 * RATE_PER_HOUR, 5), "requests": reqs,
              "controller_events": [e for e in events if window[0] - 600 <= e.get("t", 0) <= window[1] + 900
                                    and e.get("event") != "vm_power"]}
    out.write_text(json.dumps(result, indent=1) + "\n")
    say(f"saved {out}")
    print_table([result])
    if strategy == "always-on":
        say("the VM is still up and held; next strategy deallocates it, or run scripts/cloud_down.sh")


def window_minutes(a: argparse.Namespace) -> float:
    times = request_times(0.0, a.pattern, a.requests, a.interval, a.burst, a.gap)
    return (a.lead + times[-1] + a.tail) / 60


def wait_for_budget(a: argparse.Namespace) -> None:
    """Lag and lead need the controller to start the VM, which it does only while today's VM
    minutes (UTC day) are under the budget. If the window would not fit, wait for the next day."""
    out = agg(f"cat {ELASTIC}/state.json", check=False)
    try:
        spent = float(json.loads(out).get("vm_minutes_today", 0.0))
    except (json.JSONDecodeError, ValueError, AttributeError):
        say("could not read the controller's state; carrying on without the budget check")
        return
    need = window_minutes(a) + 30
    if BUDGET_MIN - spent >= need:
        say(f"budget: {spent:.0f} of {BUDGET_MIN} VM minutes used today (UTC), {need:.0f} needed")
        return
    now = time.time()
    next_day = (int(now) // 86400 + 1) * 86400 + 120
    say(f"budget: {spent:.0f} of {BUDGET_MIN} VM minutes used today (UTC), {need:.0f} needed; "
        f"waiting until {time.strftime('%H:%M', time.localtime(next_day))} (next UTC day)")
    time.sleep(max(0.0, next_day - now))


def print_table(results: list[dict]) -> None:
    print(f"\n{'strategy':10s} {'pattern':8s} {'VM min':>7s} {'of window':>9s} {'cost $':>8s} {'waits (s)':28s} {'missed':>6s} {'rounds':>7s}")
    for r in results:
        waits = [q.get("wait_s") for q in r["requests"]]
        missed = sum(1 for q in r["requests"] if q.get("missed_deadline"))
        rounds = "/".join(str(q.get("rounds", 0)) for q in r["requests"])
        print(f"{r['strategy']:10s} {r.get('pattern', 'steady'):8s} {r['vm_minutes']:7.1f} {r['window_min']:9.1f} {r['vm_cost_usd']:8.4f} "
              f"{' '.join('-' if w is None else f'{w:.0f}' for w in waits):28s} {missed:6d} {rounds:>7s}")
    print()


def report(a: argparse.Namespace) -> None:
    results = []
    for s in ("always-on", "lag", "lead"):
        f = ROOT / "logs" / f"e6-{s}-{a.tag}.json"
        if f.exists():
            results.append(json.loads(f.read_text()))
    if not results:
        raise SystemExit(f"no results for tag {a.tag}")
    print_table(results)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("strategy", choices=["always-on", "lag", "lead", "report"])
    p.add_argument("--tag", required=True, help="names this repetition, e.g. a")
    p.add_argument("--requests", type=int, default=4)
    p.add_argument("--interval", type=int, default=600)
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--idle", type=int, default=120)
    p.add_argument("--lead", type=int, default=120)
    p.add_argument("--deadline", type=int, default=60)
    p.add_argument("--first", type=int, default=180, help="seconds from setup to the first request")
    p.add_argument("--pattern", choices=["steady", "spike"], default="steady")
    p.add_argument("--burst", type=int, default=3, help="spike: requests per burst")
    p.add_argument("--gap", type=int, default=240, help="spike: seconds between requests in a burst")
    p.add_argument("--tail", type=int, default=600, help="seconds after the last request in the window")
    a = p.parse_args()
    if not a.tag.replace("-", "").isalnum() or a.tag != a.tag.lower() or len(a.tag) > 8:
        raise SystemExit("--tag: up to 8 lower-case letters, digits or hyphens")
    if not (1 <= a.requests <= 10 and 120 <= a.interval <= 3600 and 1 <= a.rounds <= 10):
        raise SystemExit("--requests 1-10, --interval 120-3600, --rounds 1-10")
    if not 120 <= a.tail <= 3600:
        raise SystemExit("--tail 120-3600")
    if a.pattern == "spike" and not (2 <= a.burst <= a.requests and 180 <= a.gap
                                     and (a.burst - 1) * a.gap < a.interval):
        raise SystemExit("spike: --burst 2..requests, --gap >= 180, and a burst must end before the next "
                         "starts ((burst-1)*gap < interval)")
    (report if a.strategy == "report" else experiment)(a)


if __name__ == "__main__":
    sys.exit(main())
