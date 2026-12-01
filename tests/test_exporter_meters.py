"""Client-rounds, per-site bytes and enrolled sites in the exporter (task 10.6)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy" / "monitoring"))
import fedfleet_exporter as ex  # noqa: E402


def row(rnd, sites, registered=3, ts=1795081591.0):
    return {"round": rnd, "train_round_seconds": 10.0, "bytes_per_update": 1000, "bytes_down": 3000,
            "nodes_registered": registered, "timestamp": ts + rnd,
            "sites": [{"site": s, "bytes_up": b} if b is not None else {"site": s} for s, b in sites]}


def test_meters(tmp_path):
    p = tmp_path / "rounds.jsonl"
    rows = [{"round": 0, "timestamp": 1795081590.0},
            row(1, [(0, 250), (1, 250), (2, 250)]),
            row(2, [(0, None), (2, 250)], registered=4)]           # site 1 dropped; one older-style row
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    run = ex.Run(p, "r")
    run.poll(None)
    text = ex.render([run])
    assert 'fedfleet_client_rounds_total{run="r"} 5.0' in text
    assert 'fedfleet_site_rounds_total{run="r",site="0"} 2.0' in text
    assert 'fedfleet_site_rounds_total{run="r",site="1"} 1.0' in text
    assert 'fedfleet_site_bytes_up_total{run="r",site="0"} 1250.0' in text   # 250 + update size 1000
    assert 'fedfleet_nodes_enrolled{run="r"} 4.0' in text
    assert text.count("# TYPE fedfleet_site_rounds_total counter") == 1
