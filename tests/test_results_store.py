"""scripts/results.py (14.1) and scripts/plots.py (14.7) on a temporary store."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import results as rs  # noqa: E402


def test_add_verify_index(tmp_path):
    src = tmp_path / "e6-lag-b.json"
    src.write_text(json.dumps({"x": 1, "path": str(Path.home() / "fedfleet")}))
    store = tmp_path / "results"
    d = rs.add("e6", "b", [src], {"pattern": "steady"}, "note", "e6_run.py", store=store)
    m = json.loads((d / "manifest.json").read_text())
    assert m["params"] == {"pattern": "steady"} and m["files"][0]["name"] == "e6-lag-b.json"
    assert str(Path.home()) not in (d / "e6-lag-b.json").read_text()      # home folder replaced by ~
    assert rs.verify(store) == []
    assert "| e6 | b |" in rs.index(store)
    (d / "e6-lag-b.json").write_text("{}")
    assert rs.verify(store) == ["e6/b/e6-lag-b.json: changed since it was added"]
    with pytest.raises(SystemExit):
        rs.add("e6", "b", [src], {}, "", "", store=store)                  # never overwrites


def test_scan():
    assert rs.problems("tailnet 100.69.230.89, private 10.42.0.1, 192.168.1.4") == []
    assert rs.problems("source 45.64.27.195") == ["public IP address 45.64.27.195"]
    assert rs.problems("source 45.64.27.195", allow_ip=True) == []
    assert rs.problems("https://x.blob.core.windows.net/c?sv=2024&sig=AbCdEf0123456789%2B") == ["SAS signature"]
    assert rs.problems("Authorization: Bearer abcdefghijklmnopqrstuvwxyz") == ["bearer token"]
    assert rs.problems("flwr 1.38.0, accuracy 0.5205, 1795081591.46") == []


def test_secret_file_refused(tmp_path):
    f = tmp_path / "x.json"
    f.write_text('{"auth": "Bearer abcdefghijklmnopqrstuvwxyz"}')
    with pytest.raises(SystemExit, match="bearer token"):
        rs.add("e6", "z", [f], {}, "", "", store=tmp_path / "results")
    assert not (tmp_path / "results").exists()


def test_plots(tmp_path):
    pytest.importorskip("matplotlib")
    import plots
    store = tmp_path / "results"
    for strategy, minutes, waits in (("always-on", 42.0, [10, 9]), ("lag", 21.2, [95, 109]), ("lead", 23.7, [8, 12])):
        f = tmp_path / f"e6-{strategy}-b.json"
        f.write_text(json.dumps({"strategy": strategy, "tag": "b", "pattern": "steady", "vm_minutes": minutes,
                                 "deadline_s": 60, "requests": [{"wait_s": w, "missed_deadline": w > 60} for w in waits]}))
        rs.add("e6", f"b-{strategy}", [f], {}, "", "", store=store)
    s = plots.e6_summary(plots.load_e6(store))
    assert s["steady"]["lag"]["missed"] == 2 and s["steady"]["lead"]["vm_minutes"] == [23.7]
    lg = tmp_path / "loadgen-x.json"
    lg.write_text(json.dumps({"tag": "x", "engine": "sim", "data": "~/data/real.pkl", "steps": [
        {"clients": n, "rounds": [{"train_round_seconds": 10.0 * n, "bytes_up": 1024 * n, "global_acc": 0.5,
                                   "nodes_replied": n}]} for n in (10, 30)]}))
    rs.add("loadgen", "x", [lg], {}, "", "", store=store)
    assert [st["clients"] for st in plots.load_scaling(store)] == [10, 30]
    assert not plots.load_scaling(store)[0]["synthetic"]
    out = tmp_path / "fig"
    assert plots.plot_e6(store, out).exists() and plots.plot_scaling(store, out).exists()
    assert plots.plot_chaos(store, out) is None                         # nothing stored for chaos
    first = (out / "e6.svg").read_bytes()
    plots.plot_e6(store, out)
    assert (out / "e6.svg").read_bytes() == first                       # no timestamp: same file


def test_real_chaos_file_plots(tmp_path):
    pytest.importorskip("matplotlib")
    import plots
    assert rs.verify() == []                                            # the committed store is intact
    assert len(plots.load_chaos()) == 7
    assert plots.plot_chaos(out=tmp_path).exists()
