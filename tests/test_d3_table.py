"""scripts/d3_table.py: the 3.3 table from one d3_load.sh result folder."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import d3_table  # noqa: E402

VMSTAT = """procs -----------memory---------- ---swap-- -----io---- -system-- -------cpu------- -----timestamp-----
 r  b   swpd   free   buff  cache   si   so    bi    bo   in   cs us sy id wa st gu                 IST
 1  0      0 7959216   5184 151220    0    0  2744    27  239    1  1  1 98  0  0  0 2026-12-13 10:00:00
 2  0      0 7959208   5184 151296    0    0     0     0   85   67 30 10 60  0  0  0 2026-12-13 10:00:05
 1  0      0 7959208   5184 151296    0    0     0     0   85   67 10 10 80  0  0  0 2026-12-13 10:00:10
"""


def make(tmp, level="normal", power="running"):
    d = tmp / f"d3-{level}-x"
    d.mkdir()
    (d / "meta.json").write_text(json.dumps({"level": level, "users": 10, "seconds": 180, "start": 1000,
                                             "end": 1180, "runs_in_progress": 1, "run": "fedfleet-runs-a",
                                             "k6_exit": 0}))
    (d / "summary.json").write_text(json.dumps({"metrics": {
        "http_reqs": {"count": 1080, "rate": 6.0},
        "http_req_duration": {"med": 40.0, "p(95)": 120.0, "max": 300.0},
        "http_req_failed": {"value": 0.0}}}))
    (d / "vmstat.log").write_text(VMSTAT)
    (d / "memory.log").write_text(f"1005 3000 {60 * 2**20} {500 * 2**20}\n1010 3200 {70 * 2**20} {700 * 2**20}\n")
    ov = {"sites": {"online": 3, "azure_site": {"vm_power": power}}}
    (d / "overview_before.json").write_text(json.dumps(ov))
    (d / "overview_after.json").write_text(json.dumps(ov))
    (d / "metrics.json").write_text(json.dumps({"rounds": [
        {"round": 1, "timestamp": 990, "seconds": 50},          # before the level: left out
        {"round": 2, "timestamp": 1050, "seconds": 20},
        {"round": 3, "timestamp": 1100, "seconds": 30}]}))
    return d


RATES = {"aggregator": {"ocpus": 2, "memory_gb": 12, "usd_per_ocpu_hour": 0.01, "usd_per_gb_hour": 0.0015},
         "sites": {"2": {"usd_per_hour": 0.0448}}}


def test_row_from_a_folder(tmp_path):
    r = d3_table.row(make(tmp_path), RATES)
    assert r["requests"] == 1080 and r["throughput_rps"] == 6.0
    assert (r["median_ms"], r["p95_ms"], r["error_pct"]) == (40, 120, 0.0)
    assert (r["cpu_avg_pct"], r["cpu_peak_pct"]) == (30, 40)      # since-boot line skipped
    assert (r["mem_used_avg_mb"], r["mem_used_peak_mb"]) == (3100, 3200)
    assert (r["api_mem_peak_mb"], r["superlink_mem_peak_mb"]) == (70, 700)
    assert r["instances"] == 2 and r["rounds_during"] == 2 and r["round_median_s"] == 25.0
    assert r["cost_machines_usd_h"] == round(0.038 + 0.0448, 4)
    assert r["requests_per_day_if_sustained"] == 518400


def test_azure_off_is_one_instance_and_table_prints(tmp_path):
    r = d3_table.row(make(tmp_path, "low", "deallocated"), RATES)
    assert r["instances"] == 1 and r["cost_machines_usd_h"] == 0.038
    t = d3_table.table([r])
    assert "| low | 10 |" in t and "aggregator)" in t and "100,000" in t
