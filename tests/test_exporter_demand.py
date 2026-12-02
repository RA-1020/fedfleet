"""8.2: the demand signal KEDA reads for the cluster's site 2 (/demand.json)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy" / "monitoring"))
import fedfleet_exporter as ex  # noqa: E402


def _state(tmp_path, **kw):
    f = tmp_path / "state.json"
    f.write_text(json.dumps({"last_tick": 1000.0, "queue_length": 0, **kw}))
    return f


def test_wanted_follows_the_vm(tmp_path):
    for power, wanted in (("running", 1), ("starting", 1), ("deallocated", 0), ("deallocating", 0)):
        code, doc = ex.demand(_state(tmp_path, vm_power=power), now=1010.0)
        assert code == 200 and doc["wanted"] == wanted and doc["vm_power"] == power


def test_stale_or_missing_state_is_503(tmp_path):
    assert ex.demand(_state(tmp_path, vm_power="running"), now=1000.0 + 121)[0] == 503
    assert ex.demand(tmp_path / "absent", now=0.0)[0] == 503
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    assert ex.demand(bad, now=0.0)[0] == 503
