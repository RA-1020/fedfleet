#!/usr/bin/env python3
"""D3 section 3.3: the low / normal / peak table from scripts/d3_load.sh's result folders.

    python3 scripts/d3_table.py                      # every ~/fedfleet-loadtest/d3-* folder
    python3 scripts/d3_table.py DIR [DIR ...]        # given folders
    python3 scripts/d3_table.py --json out.json ...  # also write the rows as JSON

Columns: console users and training runs (the load); requests, throughput and response times (k6,
all routes together); CPU busy (100 - idle, vmstat every 5 s; the aggregator has 2 OCPUs) and
memory in use (machine-wide, and the control API's and SuperLink's own cgroups); instances
running (the aggregator, plus the Azure site when its VM was running at the start or end); the
median training round during the level; and the estimated cost per hour at list prices
(deploy/rates.toml for the machines; Cloudflare Workers for the requests, had they come through
the gateway). Standard library only, so it runs on the aggregator.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORDER = {"low": 0, "normal": 1, "peak": 2, "stress": 3}
# Cloudflare Workers Paid (Standard): 10 million requests a month included, then $0.30 per million
# (developers.cloudflare.com/workers/platform/pricing, read 12 Dec 2026). The marginal rate is used:
# what the extra requests of this level would cost. The Free plan allows 100,000 a day.
WORKERS_USD_PER_MILLION = 0.30
WORKERS_FREE_PER_DAY = 100_000


def _load(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _vmstat_busy(p: Path) -> list[float]:
    """CPU busy % per sample: 100 - id, with the column found from vmstat's own header."""
    busy, cols = [], None
    try:
        lines = p.read_text().splitlines()
    except OSError:
        return busy
    for ln in lines:
        t = ln.split()
        if t and t[0] == "r" and "id" in t:
            cols = t
        elif cols and t and t[0].isdigit():
            try:
                busy.append(100.0 - float(t[cols.index("id")]))
            except (ValueError, IndexError):
                pass
    return busy[1:] if len(busy) > 1 else busy     # vmstat's first line is the average since boot


def _memory(p: Path) -> dict:
    used, api, sl = [], [], []
    try:
        for ln in p.read_text().splitlines():
            t = ln.split()
            if len(t) != 4:
                continue
            for vals, v, scale in ((used, t[1], 1), (api, t[2], 1 / 2**20), (sl, t[3], 1 / 2**20)):
                if v.isdigit():
                    vals.append(int(v) * scale)
    except OSError:
        pass
    pk = lambda xs: round(max(xs)) if xs else None
    return {"mem_used_avg_mb": round(statistics.mean(used)) if used else None, "mem_used_peak_mb": pk(used),
            "api_mem_peak_mb": pk(api), "superlink_mem_peak_mb": pk(sl)}


def _azure_on(*overviews: dict) -> bool:
    for o in overviews:
        az = (o.get("sites") or {}).get("azure_site") or {}
        if az.get("vm_power") in ("running", "starting"):
            return True
    return False


def _ts(x) -> float | None:
    if isinstance(x, (int, float)):
        return float(x)
    return None


def row(d: Path, rates: dict) -> dict:
    meta, s = _load(d / "meta.json"), _load(d / "summary.json").get("metrics", {})
    before, after = _load(d / "overview_before.json"), _load(d / "overview_after.json")
    reqs = s.get("http_reqs", {})
    dur = s.get("http_req_duration", {})
    failed = s.get("http_req_failed", {})
    busy = _vmstat_busy(d / "vmstat.log")
    r = {"level": meta.get("level", d.name), "users": meta.get("users"),
         "training_runs": meta.get("runs_in_progress"), "seconds": meta.get("seconds"),
         "requests": int(reqs.get("count", 0)) or None,
         "throughput_rps": round(reqs["rate"], 2) if "rate" in reqs else None,
         "median_ms": round(dur["med"]) if "med" in dur else None,
         "p95_ms": round(dur["p(95)"]) if "p(95)" in dur else None,
         "max_ms": round(dur["max"]) if "max" in dur else None,
         "error_pct": round(100 * failed.get("value", failed.get("rate", 0)), 2) if failed else None,
         "cpu_avg_pct": round(statistics.mean(busy)) if busy else None,
         "cpu_peak_pct": round(max(busy)) if busy else None,
         **_memory(d / "memory.log"),
         "sites_online": (after.get("sites") or {}).get("online"),
         "k6_exit": meta.get("k6_exit"), "folder": d.name}
    azure = _azure_on(before, after)
    r["instances"] = 1 + int(azure)
    r["instances_detail"] = "aggregator" + (" + Azure site" if azure else "")
    # Training rounds that ended during the level
    start, end = meta.get("start"), meta.get("end")
    rounds = (_load(d / "metrics.json").get("rounds") or []) if meta.get("run") else []
    inside = [x for x in rounds if start and end and _ts(x.get("timestamp")) and start <= _ts(x["timestamp"]) <= end + 5]
    secs = [x["seconds"] for x in inside if isinstance(x.get("seconds"), (int, float))]
    r["rounds_during"] = len(inside) if meta.get("run") else None
    r["round_median_s"] = round(statistics.median(secs), 1) if secs else None
    # Cost per hour at list prices
    agg = rates.get("aggregator", {})
    agg_h = agg.get("usd_per_hour") or (agg.get("ocpus", 0) * agg.get("usd_per_ocpu_hour", 0)
                                        + agg.get("memory_gb", 0) * agg.get("usd_per_gb_hour", 0))
    az_h = (rates.get("sites", {}).get("2") or {}).get("usd_per_hour", 0.0) if azure else 0.0
    rps = r["throughput_rps"] or 0.0
    req_h = rps * 3600 * WORKERS_USD_PER_MILLION / 1e6
    r["cost_machines_usd_h"] = round(agg_h + az_h, 4)
    r["cost_requests_usd_h"] = round(req_h, 4)
    r["cost_total_usd_h"] = round(agg_h + az_h + req_h, 4)
    r["requests_per_day_if_sustained"] = round(rps * 86400)
    return r


def table(rows: list[dict]) -> str:
    f = lambda v, suf="": "–" if v is None else f"{v:,}{suf}" if isinstance(v, int) else f"{v}{suf}"
    out = ["| Level | Users | Training runs | Requests | Throughput (req/s) | Median / p95 (ms) | Errors | "
           "CPU avg / peak | Memory used avg / peak (MB) | API / SuperLink peak (MB) | Instances | "
           "Training round (median s) | Est. cost ($/h) |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(
            f"| {r['level']} | {f(r['users'])} | {f(r['training_runs'])} | {f(r['requests'])} | "
            f"{f(r['throughput_rps'])} | {f(r['median_ms'])} / {f(r['p95_ms'])} | {f(r['error_pct'], '%')} | "
            f"{f(r['cpu_avg_pct'], '%')} / {f(r['cpu_peak_pct'], '%')} | "
            f"{f(r['mem_used_avg_mb'])} / {f(r['mem_used_peak_mb'])} | "
            f"{f(r['api_mem_peak_mb'])} / {f(r['superlink_mem_peak_mb'])} | "
            f"{r['instances']} ({r['instances_detail']}) | {f(r['round_median_s'])} | "
            f"{r['cost_total_usd_h']:.4f} |")
    out.append("")
    out.append("Cost: machines at list price (Oracle A1 2 OCPU + 12 GB; Azure B2s when running; the A1 is "
               "Always Free, so the bill for it is $0) plus the requests at Cloudflare Workers Paid's "
               f"${WORKERS_USD_PER_MILLION} per million. Requests a day if sustained: "
               + ", ".join(f"{r['level']} {r['requests_per_day_if_sustained']:,}" for r in rows)
               + f" (the Workers Free plan allows {WORKERS_FREE_PER_DAY:,}).")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dirs", nargs="*", type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--rates", type=Path, default=ROOT / "deploy" / "rates.toml")
    a = ap.parse_args(argv)
    dirs = a.dirs or sorted((Path.home() / "fedfleet-loadtest").glob("d3-*"))
    dirs = [d for d in dirs if (d / "meta.json").is_file()]
    if not dirs:
        print("no d3 result folders (each needs meta.json)")
        return 1
    with open(a.rates, "rb") as fh:
        rates = tomllib.load(fh)
    rows = sorted((row(d, rates) for d in dirs), key=lambda r: (ORDER.get(r["level"], 9), r["folder"]))
    print(table(rows))
    if a.json:
        a.json.write_text(json.dumps(rows, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
