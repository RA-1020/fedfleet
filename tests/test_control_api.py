"""Checks for deploy/control_api/app.py with a fake home folder and a stubbed flwr (no VM needed)."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(tempfile.mkdtemp())
os.environ["HOME"] = str(HOME)
os.environ["FEDFLEET_DIR"] = str(ROOT)
os.environ["FEDFLEET_ORIGIN_KEY"] = "test-origin-key"
os.environ["FEDFLEET_AUDIT"] = str(HOME / "audit.jsonl")
os.environ["FEDFLEET_FLWR_CACHE_S"] = "0"     # every test sees its own fake flwr answers
os.environ["FEDFLEET_FLWR_STALE_S"] = "0"     # and no stale answers either
os.environ["FEDFLEET_SHARED_S"] = "0"        # and every request builds its own answer (shared answers tested directly)
os.environ["FEDFLEET_FLWR_REFRESH_S"] = "0"   # no background refresher in tests (tested directly)
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "deploy" / "control_api"))
from test_cost import ROWS  # noqa: E402

(HOME / "fedfleet-runs-crash").mkdir()
(HOME / "fedfleet-runs-crash" / "rounds.jsonl").write_text("\n".join(json.dumps(r) for r in ROWS) + "\n")
(HOME / "fedfleet-runs-e9" / "a").mkdir(parents=True)
(HOME / "fedfleet-runs-e9" / "a" / "rounds.jsonl").write_text(json.dumps(ROWS[0]) + "\n")

import app as api  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

c = TestClient(api.app)
# No aggregator in tests: three sites online and no run in progress, unless a test says otherwise.
api._online_sites = lambda fresh=False: 3
api._run_active = lambda run_id: False
api._flwr_json = lambda *args: {"runs": [], "nodes": []}       # no run in progress
KEY = {"X-FedFleet-Origin-Key": "test-origin-key"}


def test_healthz_open_rest_needs_key():
    assert c.get("/healthz").status_code == 200
    for path in ("/status", "/runs", "/runs/fedfleet-runs-crash"):
        assert c.get(path).status_code == 401
        assert c.get(path, headers={"X-FedFleet-Origin-Key": "wrong"}).status_code == 401
    assert c.post("/runs", json={"name": "x"}).status_code == 401


def test_runs_and_detail():
    r = c.get("/runs", headers=KEY).json()
    names = {x["run"] for x in r["runs"]}
    assert names == {"fedfleet-runs-crash", "fedfleet-runs-e9/a"}
    d = c.get("/runs/fedfleet-runs-crash", headers=KEY).json()
    assert d["rounds"] == 3 and d["cost_basis"] == "computed" and len(d["per_round"]) == 3
    assert c.get("/runs/nope", headers=KEY).status_code == 404
    assert c.get("/runs/fedfleet-runs-e9/a", headers=KEY).status_code == 200


def test_status():
    s = c.get("/status", headers=KEY).json()
    assert s["runs"] == 2 and "fedfleet-superlink" in s["services"]
    assert s["latest_round"]["run"] in {"fedfleet-runs-crash", "fedfleet-runs-e9/a"}


def test_start_run_validation_and_command():
    for bad in ({"name": "Bad Name"}, {"name": "ok", "rounds": 50}, {"name": "ok", "min_nodes": 9},
                {"name": "ok", "round_timeout": 5}, {"name": "ok", "compression": "zip"},
                {"name": "ok", "topk_ratio": 0}):
        assert c.post("/runs", json=bad, headers=KEY).status_code == 422, bad
    assert c.post("/runs", json={"name": "crash"}, headers=KEY).status_code == 409   # folder exists
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "Successfully started run 123456\n", "")
    orig = api.subprocess.run
    api.subprocess.run = fake_run
    try:
        r = c.post("/runs", json={"name": "demo-1", "rounds": 2, "min_nodes": 3, "compression": "topk-int8",
                                  "topk_ratio": 0.05}, headers=KEY)
        assert r.status_code == 202 and r.json()["run_id"] == "123456", r.text
        cmd = seen["cmd"]
        assert cmd[1:4] == ["run", str(ROOT), "fedfleet-vm"] and cmd[4] == "--run-config"
        cfg = cmd[5]
        for part in ("num-server-rounds=2", "min-nodes=3", 'metrics-dir="~/fedfleet-runs-demo-1"',
                     "head-only=true", "site-eval=false", "rates-path=", 'compression="topk-int8"',
                     "topk-ratio=0.05", "error-feedback=true", "seed=-1"):
            assert part in cfg, (part, cfg)
        api.subprocess.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "Connection unavailable")
        r = c.post("/runs", json={"name": "demo-2"}, headers=KEY)
        assert r.status_code == 502 and "Connection unavailable" in r.json()["detail"]
    finally:
        api.subprocess.run = orig


def test_run_config_carries_dp_settings():
    cfg = api._run_config(api.RunRequest(name="dp-z05", dp=True, dp_noise_multiplier=0.05), "/tmp/m")
    assert "dp=true" in cfg and "dp-noise-multiplier=0.05" in cfg
    assert "dp-clip-norm=1.5" in cfg and "dp-delta=1e-05" in cfg
    off = api._run_config(api.RunRequest(name="plain"), "/tmp/m")
    assert "dp=false" in off


def test_resume_rules_and_command():
    # no folder / no checkpoint
    assert c.post("/runs", json={"name": "nothing-here", "rounds": 8, "resume": True}, headers=KEY).status_code == 409
    assert c.post("/runs", json={"name": "crash", "rounds": 9, "resume": True}, headers=KEY).status_code == 409
    restored = HOME / "fedfleet-runs-restored"
    restored.mkdir()
    (restored / "latest_checkpoint.pt").write_bytes(b"x")
    (restored / "rounds.jsonl").write_text("".join(json.dumps({"round": r, "global_acc": 0.5}) + "\n" for r in range(6)))
    assert c.post("/runs", json={"name": "restored", "rounds": 5, "resume": True}, headers=KEY).status_code == 409
    r = c.post("/runs", json={"name": "restored", "rounds": 8, "resume": True, "dp": True}, headers=KEY)
    assert r.status_code == 409 and "without DP noise" in r.json()["detail"]
    noisy = HOME / "fedfleet-runs-noisy"
    noisy.mkdir()
    (noisy / "latest_checkpoint.pt").write_bytes(b"x")
    dp = {"noise_multiplier": 0.2, "clip_norm": 1.5, "sites": 3, "delta": 1e-5, "epsilon": 57.3}
    (noisy / "rounds.jsonl").write_text("".join(json.dumps({"round": r, "dp": dp}) + "\n" for r in (1, 2)))
    for body, word in (({}, "with DP noise"), ({"dp": True, "dp_noise_multiplier": 1.0}, "original noise"),
                       ({"dp": True, "dp_noise_multiplier": 0.2, "dp_delta": 1e-6}, "original noise")):
        r = c.post("/runs", json={"name": "noisy", "rounds": 5, "resume": True, **body}, headers=KEY)
        assert r.status_code == 409 and word in r.json()["detail"], (body, r.text)
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "Successfully started run 42\n", "")
    orig = api.subprocess.run
    api.subprocess.run = fake_run
    try:
        r = c.post("/runs", json={"name": "restored", "rounds": 8, "resume": True}, headers=KEY)
        assert r.status_code == 202 and r.json()["rounds_done_before"] == 5, r.text
        assert "resume=true" in seen["cmd"][5] and "num-server-rounds=8" in seen["cmd"][5]
        r = c.post("/runs", json={"name": "noisy", "rounds": 5, "resume": True, "dp": True,
                                  "dp_noise_multiplier": 0.2}, headers=KEY)
        assert r.status_code == 202 and r.json()["rounds_done_before"] == 2, r.text
        r = c.post("/runs", json={"name": "fresh-one"}, headers=KEY)
        assert r.status_code == 202 and "resume=false" in seen["cmd"][5]
    finally:
        api.subprocess.run = orig


def test_secagg_settings_and_refusals():
    r = c.post("/runs", json={"name": "sa-bad", "secagg": True, "compression": "int8"}, headers=KEY)
    assert r.status_code == 422 and "secagg" in r.json()["detail"]
    cfg = api._run_config(api.RunRequest(name="sa", secagg=True, dp=True, dp_noise_multiplier=0.2), "/tmp/m")
    assert "secagg=true" in cfg and "dp=true" in cfg
    cfg = api._run_config(api.RunRequest(name="sa"), "/tmp/m")
    assert "secagg=false" in cfg
    assert "secagg=true" in api._run_config(api.RunRequest(name="sa", secagg=True), "/tmp/m")
    # resume must keep the aggregation mode of the original run
    folder = HOME / "fedfleet-runs-sa-run"
    folder.mkdir()
    (folder / "latest_checkpoint.pt").write_bytes(b"x")
    (folder / "rounds.jsonl").write_text("".join(json.dumps({"round": r, "secagg": {"aggregated": True}}) + "\n" for r in (1, 2)))
    r = c.post("/runs", json={"name": "sa-run", "rounds": 4, "resume": True}, headers=KEY)
    assert r.status_code == 409 and "it ran with secagg" in r.json()["detail"]
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "Successfully started run 7\n", "")
    orig = api.subprocess.run
    api.subprocess.run = fake_run
    try:
        r = c.post("/runs", json={"name": "sa-run", "rounds": 4, "resume": True, "secagg": True}, headers=KEY)
        assert r.status_code == 202 and r.json()["secagg"] is True and "secagg=true" in seen["cmd"][5], r.text
    finally:
        api.subprocess.run = orig


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_epsilon_budget_rules():
    for body in ({"dp_max_epsilon": 50}, {"dp": True, "dp_noise_multiplier": 0.0, "dp_max_epsilon": 50}):
        r = c.post("/runs", json={"name": "budget-bad", **body}, headers=KEY)
        assert r.status_code == 422 and "unbounded" in r.json()["detail"], (body, r.text)
    cfg = api._run_config(api.RunRequest(name="b", dp=True, dp_noise_multiplier=0.2, dp_max_epsilon=80), "/tmp/m")
    assert "dp-max-epsilon=80.0" in cfg
    spent = HOME / "fedfleet-runs-spent"
    spent.mkdir()
    (spent / "latest_checkpoint.pt").write_bytes(b"x")
    dp = {"noise_multiplier": 0.2, "clip_norm": 1.5, "sites": 3, "delta": 1e-5, "epsilon": 77.37, "releases": 3, "max_epsilon": 70.0}
    (spent / "rounds.jsonl").write_text("".join(json.dumps({"round": r, "dp": dp}) + "\n" for r in (1, 2, 3)))
    base = {"name": "spent", "rounds": 6, "resume": True, "dp": True, "dp_noise_multiplier": 0.2}
    r = c.post("/runs", json={**base, "dp_max_epsilon": 70}, headers=KEY)
    assert r.status_code == 409 and "budget already spent" in r.json()["detail"], r.text
    for other in (0, 100):                                   # the run's budget cannot change
        r = c.post("/runs", json={**base, "dp_max_epsilon": other}, headers=KEY)
        assert r.status_code == 409 and "original dp_max_epsilon" in r.json()["detail"], (other, r.text)
    within = HOME / "fedfleet-runs-within"
    within.mkdir()
    (within / "latest_checkpoint.pt").write_bytes(b"x")
    (within / "rounds.jsonl").write_text(json.dumps({"round": 3, "dp": {**dp, "max_epsilon": 100.0}}) + "\n")
    base = {**base, "name": "within"}
    orig = api.subprocess.run
    api.subprocess.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "Successfully started run 7\n", "")
    try:
        r = c.post("/runs", json={**base, "dp_max_epsilon": 100}, headers=KEY)
        assert r.status_code == 202 and r.json()["dp_max_epsilon"] == 100, r.text
    finally:
        api.subprocess.run = orig


def test_dp_with_compression_refused():
    r = c.post("/runs", json={"name": "dp-comp", "dp": True, "compression": "int8"}, headers=KEY)
    assert r.status_code == 422 and "clipping bound" in r.json()["detail"], r.text


def test_resume_refused_when_next_round_passes_the_budget():
    # the live case of 24 Nov: 4 releases at z 0.2 (epsilon 96.12), max_epsilon 100, a 5th would be 114.19
    d = HOME / "fedfleet-runs-at-limit"
    d.mkdir()
    (d / "latest_checkpoint.pt").write_bytes(b"x")
    dp = {"noise_multiplier": 0.2, "clip_norm": 1.5, "sites": 3, "delta": 1e-5, "epsilon": 96.12,
          "releases": 4, "max_epsilon": 100.0}
    (d / "rounds.jsonl").write_text("".join(json.dumps({"round": r, "dp": dp}) + "\n" for r in (1, 2, 3, 4)))
    r = c.post("/runs", json={"name": "at-limit", "rounds": 6, "resume": True, "dp": True,
                              "dp_noise_multiplier": 0.2, "dp_max_epsilon": 100}, headers=KEY)
    assert r.status_code == 409 and "one more round would pass" in r.json()["detail"], r.text


def test_busy_run_and_too_few_sites_refused():
    d = HOME / "fedfleet-runs-busy"
    d.mkdir()
    (d / "latest_checkpoint.pt").write_bytes(b"x")
    (d / "rounds.jsonl").write_text(json.dumps({"round": 1}) + "\n")
    (d / "active_run.json").write_text(json.dumps({"run_id": "99"}))
    api._run_active = lambda run_id: run_id == "99"
    try:
        r = c.post("/runs", json={"name": "busy", "rounds": 4, "resume": True}, headers=KEY)
        assert r.status_code == 409 and "still in progress" in r.json()["detail"], r.text
    finally:
        api._run_active = lambda run_id: False
    api._online_sites = lambda fresh=False: 2
    try:
        r = c.post("/runs", json={"name": "needs-three", "min_nodes": 3}, headers=KEY)
        assert r.status_code == 409 and "only 2 site(s) online" in r.json()["detail"], r.text
        assert not (HOME / "fedfleet-runs-needs-three").exists()
    finally:
        api._online_sites = lambda fresh=False: 3
    orig = api.subprocess.run
    api.subprocess.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "Successfully started run 55\n", "")
    try:
        r = c.post("/runs", json={"name": "marked"}, headers=KEY)
        assert r.status_code == 202, r.text
        assert json.loads((HOME / "fedfleet-runs-marked" / "active_run.json").read_text())["run_id"] == "55"
    finally:
        api.subprocess.run = orig


def test_audit_log_records_who_what_and_outcome():
    log = Path(os.environ["FEDFLEET_AUDIT"])
    before = len(log.read_text().splitlines()) if log.exists() else 0
    gw = {**KEY, "x-fedfleet-client-ip": "203.0.113.7", "x-fedfleet-client-agent": "curl/8",
          "x-fedfleet-token-id": "a1b2c3d4e5f6"}
    c.get("/healthz")                                               # not logged
    c.get("/status", headers={"x-fedfleet-client-ip": "198.51.100.1"})   # no key: 401, faked IP ignored
    orig = api.subprocess.run
    api.subprocess.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "Successfully started run 77\n", "")
    try:
        assert c.post("/runs", json={"name": "audited", "rounds": 2}, headers=gw).status_code == 202
    finally:
        api.subprocess.run = orig
    rows = [json.loads(l) for l in log.read_text().splitlines()[before:]]
    assert [r["path"] for r in rows] == ["/status", "/runs"]
    denied, started = rows
    assert denied["status"] == 401 and not denied["via_gateway"] and denied["client_ip"] != "198.51.100.1"
    assert started["status"] == 202 and started["via_gateway"] and started["client_ip"] == "203.0.113.7"
    assert started["token_id"] == "a1b2c3d4e5f6" and started["run"] == "audited" and started["run_id"] == "77"
    assert started["request"]["rounds"] == 2 and "test-origin-key" not in log.read_text()


def test_marker_keeps_the_request_for_the_watchdog():
    orig = api.subprocess.run
    api.subprocess.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "Successfully started run 88\n", "")
    try:
        assert c.post("/runs", json={"name": "wdog", "rounds": 4, "dp": True, "dp_noise_multiplier": 0.3},
                      headers=KEY).status_code == 202
        m = json.loads((HOME / "fedfleet-runs-wdog" / "active_run.json").read_text())
        assert m["run_id"] == "88" and m["request"]["rounds"] == 4
        assert m["request"]["dp_noise_multiplier"] == 0.3 and m["request"]["auto_resume"] is True
        assert c.post("/runs", json={"name": "wdog2", "auto_resume": False},
                      headers=KEY).status_code == 202
        m = json.loads((HOME / "fedfleet-runs-wdog2" / "active_run.json").read_text())
        assert m["request"]["auto_resume"] is False
    finally:
        api.subprocess.run = orig


def test_second_run_request_while_one_is_in_progress_is_refused():
    assert api._start_lock.acquire(blocking=False)
    try:
        r = c.post("/runs", json={"name": "concurrent"}, headers=KEY)
        assert r.status_code == 409 and "another run request" in r.json()["detail"]
        assert not (HOME / "fedfleet-runs-concurrent").exists()
    finally:
        api._start_lock.release()


def test_wait_for_sites_queues_the_run():
    api._online_sites = lambda fresh=False: 2
    try:
        r = c.post("/runs", json={"name": "elastic-q", "min_nodes": 3, "wait_for_sites": True}, headers=KEY)
        assert r.status_code == 202 and r.json()["queued"] is True and r.json()["needed"] == 3
        e = json.loads((HOME / "fedfleet-elastic" / "queue" / "elastic-q.json").read_text())
        assert e["request"]["wait_for_sites"] is False and e["request"]["min_nodes"] == 3
        assert c.post("/runs", json={"name": "elastic-q", "min_nodes": 3, "wait_for_sites": True},
                      headers=KEY).status_code == 409
        assert c.post("/runs", json={"name": "no-wait", "min_nodes": 3}, headers=KEY).status_code == 409
        assert [q["run"] for q in c.get("/status", headers=KEY).json()["queue"]] == ["elastic-q"]
    finally:
        api._online_sites = lambda fresh=False: 3


def test_chaos_secagg_drop_field():
    assert "chaos-secagg-drop=\"\"" in api._run_config(api.RunRequest(name="x"), "/m")
    assert "chaos-secagg-drop=\"2:3\"" in api._run_config(api.RunRequest(name="x", secagg=True, chaos_secagg_drop="2:3"), "/m")
    assert c.post("/runs", json={"name": "cd1", "chaos_secagg_drop": "2:3"}, headers=KEY).status_code == 422   # needs secagg
    for bad in ("2", "a:b", "2:3; rm -rf /", "2:3 dp=true"):
        assert c.post("/runs", json={"name": "cd2", "secagg": True, "chaos_secagg_drop": bad}, headers=KEY).status_code == 422


def test_local_dp_mode():
    cfg = api._run_config(api.RunRequest(name="ldp", dp=True, dp_mode="local"), "/tmp/m")
    assert 'dp-mode="local"' in cfg
    assert 'dp-mode="central"' in api._run_config(api.RunRequest(name="cdp", dp=True), "/tmp/m")
    r = c.post("/runs", json={"name": "ldp-sa", "dp": True, "dp_mode": "local", "secagg": True}, headers=KEY)
    assert r.status_code == 422 and "not available with secagg" in r.json()["detail"], r.text
    assert c.post("/runs", json={"name": "ldp-x", "dp": True, "dp_mode": "both"}, headers=KEY).status_code == 422
    # a local run resumed as central (or the other way) is refused: the ledgers count different things
    d = HOME / "fedfleet-runs-local"
    d.mkdir()
    (d / "latest_checkpoint.pt").write_bytes(b"x")
    dp = {"mode": "local", "noise_multiplier": 1.0, "clip_norm": 1.5, "sites": 3, "delta": 1e-5,
          "epsilon": 16.51, "releases": 2, "max_epsilon": 25.0}
    (d / "rounds.jsonl").write_text("".join(json.dumps({"round": r, "dp": dp}) + "\n" for r in (1, 2)))
    body = {"name": "local", "rounds": 4, "resume": True, "dp": True, "dp_noise_multiplier": 1.0,
            "dp_max_epsilon": 25}
    r = c.post("/runs", json=body, headers=KEY)
    assert r.status_code == 409 and "original dp_mode (local)" in r.json()["detail"], r.text
    # The budget check uses the local event (z / 2, one site): epsilon per site at z 1 is
    # 16.51 after 2 releases, 21.44 after 3 and 25.93 after 4, so with max_epsilon 25 the
    # 3rd release fits and the 4th does not.
    exceeds, _ = api._next_release_exceeds(dp, 25.0)
    assert not exceeds
    exceeds, _ = api._next_release_exceeds({**dp, "releases": 3}, 25.0)
    assert exceeds


# ------------------------------------------------------------------ v2 (console) endpoints

def test_v2_endpoints_need_the_key():
    for path in ("/tasks", "/sites", "/overview", "/estimate"):
        assert c.get(path).status_code == 401, path
    assert c.post("/runs/x/stop").status_code == 401
    assert c.post("/operations/site2", json={"action": "start", "confirm": "site2"}).status_code == 401


def test_tasks_list_and_task_in_run_config():
    t = c.get("/tasks", headers=KEY).json()
    names = {x["name"]: x for x in t["tasks"]}
    assert t["default"] == "radioml-vit" and set(names) == {"radioml-vit", "cifar10-cnn", "model-spec"}
    assert names["model-spec"]["aggregator_has_data"] is None
    assert names["cifar10-cnn"]["supports_head_only"] is False
    assert names["cifar10-cnn"]["aggregator_has_data"] is False        # nothing in the fake home
    cfg = api._run_config(api.RunRequest(name="img", task="cifar10-cnn"), "/tmp/m")
    assert 'task="cifar10-cnn"' in cfg and "head-only=false" in cfg and "lr=0.0005" in cfg
    assert 'data-path="~/fedfleet-data/cifar-10-python.tar.gz"' in cfg and 'backbone-path=""' in cfg
    radio = api._run_config(api.RunRequest(name="r"), "/tmp/m")
    assert 'task="radioml-vit"' in radio and "head-only=true" in radio and "RML2016" in radio
    r = c.post("/runs", json={"name": "bad-task", "task": "mnist"}, headers=KEY)
    assert r.status_code == 422 and "unknown task" in r.json()["detail"]


def test_resume_refused_across_tasks():
    f = HOME / "fedfleet-runs-imgrun"
    f.mkdir()
    (f / "latest_checkpoint.pt").write_bytes(b"x")
    (f / "rounds.jsonl").write_text(json.dumps({"round": 1, "task": "cifar10-cnn"}) + "\n")
    r = c.post("/runs", json={"name": "imgrun", "rounds": 3, "resume": True}, headers=KEY)
    assert r.status_code == 409 and "own task (cifar10-cnn)" in r.json()["detail"]


def test_sites_and_overview():
    orig = api._flwr_json

    def fake(*args):
        if args[0] == "supernode":
            return {"nodes": [{"node-id": "1", "status": "online", "online-at": "t", "owner-name": "x"},
                              {"node-id": "2", "status": "offline"}]}
        return {"runs": [{"run-id": "77", "status": "running", "status-details": ""}]}
    api._flwr_json = fake
    try:
        live = HOME / "fedfleet-runs-live"
        live.mkdir()
        (live / "rounds.jsonl").write_text(json.dumps({"round": 1, "global_acc": 0.3, "timestamp": 2e9,
                                                       "task": "cifar10-cnn", "mode": "full-model"}) + "\n")
        (live / "active_run.json").write_text(json.dumps({"run_id": "77", "request": {"rounds": 5}}))
        s = c.get("/sites", headers=KEY).json()
        assert s["online"] == 1 and len(s["sites"]) == 2 and "owner_name" not in s["sites"][0]
        o = c.get("/overview", headers=KEY).json()
        assert o["aggregator_reachable"] and o["sites"]["online"] == 1 and "services" in o["status"]
        top = o["runs"][0]
        assert top["run"] == "fedfleet-runs-live" and top["state"] == "running" and top["stoppable"]
        assert top["task"] == "cifar10-cnn" and top["target_rounds"] == 5
        assert {r["run"] for r in o["runs"]} >= {"fedfleet-runs-crash", "fedfleet-runs-e9/a"}
        new = HOME / "fedfleet-runs-new"                  # started, only round 0 logged so far
        new.mkdir()
        (new / "rounds.jsonl").write_text(json.dumps({"round": 0, "global_acc": 0.1, "timestamp": 3e9}) + "\n")
        (new / "active_run.json").write_text(json.dumps({"run_id": "77", "request": {"task": "cifar10-cnn"}}))
        first = c.get("/overview", headers=KEY).json()["runs"][0]
        assert first["run"] == "fedfleet-runs-new" and first["task"] == "cifar10-cnn" and first["rounds"] == 0
        (new / "active_run.json").unlink()
    finally:
        api._flwr_json = orig
        (live / "active_run.json").unlink()


def test_stop_running_and_queued_runs():
    assert c.post("/runs/never-started/stop", headers=KEY).status_code == 404
    assert c.post("/runs/Bad Name/stop", headers=KEY).status_code in (404, 422)
    q = api.ELASTIC_DIR / "queue"
    q.mkdir(parents=True, exist_ok=True)
    (q / "waiting.json").write_text(json.dumps({"queued_at": 1, "request": {"name": "waiting"}}))
    r = c.post("/runs/waiting/stop", headers=KEY)
    assert r.status_code == 202 and r.json()["stopped"] == "dequeued" and not (q / "waiting.json").exists()
    f = HOME / "fedfleet-runs-tostop"
    f.mkdir()
    (f / "active_run.json").write_text(json.dumps({"run_id": "55"}))
    api._run_active = lambda rid: False
    assert c.post("/runs/tostop/stop", headers=KEY).status_code == 409
    api._run_active = lambda rid: True
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "stopped", "")
    orig = api.subprocess.run
    api.subprocess.run = fake_run
    try:
        r = c.post("/runs/tostop/stop", headers=KEY)
        assert r.status_code == 202 and r.json()["run_id"] == "55"
        assert seen["cmd"][1:] == ["stop", "55", "fedfleet-vm"]
    finally:
        api.subprocess.run = orig
        api._run_active = lambda run_id: False


def test_estimate_uses_matching_earlier_rounds_only():
    e = c.get("/estimate?task=cifar10-cnn&rounds=4", headers=KEY).json()
    assert e["basis"] == "none"
    folder = HOME / "fedfleet-runs-est"
    folder.mkdir()
    rows = [{"round": n, "task": "radioml-vit", "mode": "head-only", "compression": "none", "nodes_replied": 3,
             "bytes_up": 84744, "cost": {"wall_seconds": s, "provider_usd": 0.001, "customer_usd": 0.002,
                                         "total_usd": 0.003}} for n, s in ((1, 10.0), (2, 20.0), (3, 30.0))]
    (folder / "rounds.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    e = c.get("/estimate?task=radioml-vit&rounds=4&min_nodes=3", headers=KEY).json()
    assert e["basis"].startswith("median") and e["samples"] >= 3 and "fedfleet-runs-est" in e["from_runs"]
    assert e["per_round"]["seconds"] == 20.0 and e["total"]["seconds"] == 80.0
    assert c.get("/estimate?task=mnist", headers=KEY).status_code == 422
    assert c.get("/estimate?task=radioml-vit&compression=int8&min_nodes=3", headers=KEY).json()["basis"] == "none"


def test_site2_operation_rules():
    body = {"action": "start", "confirm": "site2"}
    assert c.post("/operations/site2", json=body, headers=KEY).status_code == 503   # no controller state
    api.ELASTIC_DIR.mkdir(parents=True, exist_ok=True)
    state = api.ELASTIC_DIR / "state.json"
    state.write_text(json.dumps({"vm_power": "deallocated", "vm_minutes_today": 200, "budget_minutes_per_day": 180}))
    assert c.post("/operations/site2", json={**body, "confirm": "yes"}, headers=KEY).status_code == 422
    r = c.post("/operations/site2", json=body, headers=KEY)
    assert r.status_code == 409 and "budget" in r.json()["detail"]
    state.write_text(json.dumps({"vm_power": "deallocated", "vm_minutes_today": 10, "budget_minutes_per_day": 180}))
    assert c.post("/operations/site2", json=body, headers=KEY).status_code == 202
    assert json.loads((api.ELASTIC_DIR / "command.json").read_text())["action"] == "start"
    assert c.post("/operations/site2", json={"action": "stop", "confirm": "site2"}, headers=KEY).status_code == 409
    state.write_text(json.dumps({"vm_power": "running", "held_by_person": True}))
    r = c.post("/operations/site2", json={"action": "stop", "confirm": "site2"}, headers=KEY)
    assert r.status_code == 409 and "holding" in r.json()["detail"]
    (api.ELASTIC_DIR / "command.json").unlink()
    state.unlink()


MLP = {"name": "mlp", "input": [4], "classes": ["no", "yes"],
       "layers": [{"type": "linear", "out": 8}, {"type": "relu"}, {"type": "linear", "out": 2}]}


def test_specs_submit_list_decide():
    r = c.post("/specs", json={"spec": {**MLP, "layers": [{"type": "exec", "code": "x"}]}}, headers=KEY)
    assert r.status_code == 422 and "type must be one of" in r.json()["detail"]
    r = c.post("/specs", json={"spec": MLP}, headers=KEY)
    assert r.status_code == 201, r.text
    h = r.json()["hash"]
    assert r.json()["status"] == "submitted" and r.json()["params"] == 58 and "'" not in r.json()["json"]
    again = c.post("/specs", json={"spec": json.loads(json.dumps(MLP))}, headers=KEY).json()
    assert again["existing"] and again["hash"] == h
    assert any(x["hash"] == h for x in c.get("/specs", headers=KEY).json()["specs"])
    assert c.get(f"/specs/{h}", headers=KEY).json()["layers"][0]["params"] == 40
    assert c.get("/specs/" + "0" * 64, headers=KEY).status_code == 404
    assert c.get("/specs/../../etc", headers=KEY).status_code == 404
    assert c.post(f"/specs/{h}/maybe", headers=KEY).status_code == 422
    assert c.post(f"/specs/{h}/reject", headers=KEY).json()["status"] == "rejected"
    assert c.post(f"/specs/{h}/approve", headers=KEY).json()["status"] == "approved"


def test_model_spec_runs():
    h = c.post("/specs", json={"spec": {**MLP, "name": "mlp-run"}}, headers=KEY).json()["hash"]
    base = {"name": "spec-run", "task": "model-spec", "spec_hash": h, "dataset": "tab"}
    assert c.post("/runs", json={**base, "spec_hash": ""}, headers=KEY).status_code == 422
    assert c.post("/runs", json={**base, "dataset": "../x"}, headers=KEY).status_code == 422
    assert c.post("/runs", json={"name": "x1", "spec_hash": h}, headers=KEY).status_code == 422
    r = c.post("/runs", json=base, headers=KEY)
    assert r.status_code == 409 and "submitted, not approved" in r.json()["detail"]
    c.post(f"/specs/{h}/approve", headers=KEY)
    r = c.post("/runs", json={**base, "dp": True}, headers=KEY)
    assert r.status_code == 422 and "tab-test.npz" in r.json()["detail"]
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "Successfully started run 9\n", "")
    orig = api.subprocess.run
    api.subprocess.run = fake_run
    try:
        r = c.post("/runs", json=base, headers=KEY)
        assert r.status_code == 202 and r.json()["spec_hash"] == h, r.text
        cfg = seen["cmd"][5]
        assert 'task="model-spec"' in cfg and 'dataset="tab"' in cfg and "head-only=false" in cfg
        assert "model-spec='{" in cfg and '"name":"mlp-run"' in cfg
        from flwr.common.config import parse_config_args      # Flower itself must parse it back
        parsed = parse_config_args([cfg])
        from fedfleet.spec import spec_hash
        assert spec_hash(parsed["model-spec"]) == h and parsed["dataset"] == "tab"
    finally:
        api.subprocess.run = orig
    folder = HOME / "fedfleet-runs-spec-run"
    (folder / "active_run.json").unlink()
    (folder / "latest_checkpoint.pt").write_bytes(b"x")
    (folder / "rounds.jsonl").write_text(json.dumps({"round": 1, "task": "model-spec", "spec": "f" * 64}) + "\n")
    r = c.post("/runs", json={**base, "rounds": 3, "resume": True}, headers=KEY)
    assert r.status_code == 409 and "own model description" in r.json()["detail"]


def test_one_run_at_a_time_and_queue_if_busy():
    busy = HOME / "fedfleet-runs-busy-one"
    busy.mkdir()
    (busy / "active_run.json").write_text(json.dumps({"run_id": "66"}))
    (HOME / "fedfleet-runs-old-one").mkdir()                 # an old marker: Flower says it finished
    (HOME / "fedfleet-runs-old-one" / "active_run.json").write_text(json.dumps({"run_id": "65"}))
    calls = []
    orig = api._flwr_json

    def fake(*args):
        calls.append(args)
        return {"runs": [{"run-id": "65", "status": "finished:completed"},
                         {"run-id": "66", "status": "running"}]}
    api._flwr_json = fake
    try:
        r = c.post("/runs", json={"name": "second"}, headers=KEY)
        assert r.status_code == 409 and "fedfleet-runs-busy-one is in progress" in r.json()["detail"]
        r = c.post("/runs", json={"name": "second", "queue_if_busy": True}, headers=KEY)
        assert r.status_code == 202 and r.json()["queued"] and r.json()["behind"] == "fedfleet-runs-busy-one"
        q = json.loads((api.ELASTIC_DIR / "queue" / "second.json").read_text())
        assert q["request"]["queue_if_busy"] is False and q["request"]["wait_for_sites"] is False
        (api.ELASTIC_DIR / "queue" / "second.json").unlink()
        assert all(a == ("ls",) for a in calls) and len(calls) == 2    # one flwr ls per request
        api._flwr_json = lambda *args: {"runs": [{"run-id": "424242", "status": "running"}]}
        r = c.post("/runs", json={"name": "third"}, headers=KEY)        # a run started from the CLI
        assert r.status_code == 409 and "run 424242 is in progress" in r.json()["detail"]
    finally:
        api._flwr_json = orig
        (busy / "active_run.json").unlink()
        (HOME / "fedfleet-runs-old-one" / "active_run.json").unlink()


def test_flwr_answers_are_shared_briefly_and_cleared_on_start():
    calls = []
    orig, ttl = api._flwr_json, api.FLWR_CACHE_S

    def fake(*args):
        calls.append(args)
        return {"runs": [], "nodes": [{"status": "online"}]}
    api._flwr_json, api.FLWR_CACHE_S = fake, 60.0
    api._flwr_invalidate()
    try:
        for _ in range(5):
            c.get("/overview", headers=KEY)
        assert calls.count(("ls",)) == 1 and calls.count(("supernode", "ls")) == 1
        api._flwr_runs(fresh=True)                       # decisions always ask afresh
        assert calls.count(("ls",)) == 2
        api._flwr_invalidate()
        c.get("/sites", headers=KEY)
        assert calls.count(("supernode", "ls")) == 2
    finally:
        api._flwr_json, api.FLWR_CACHE_S = orig, ttl
        api._flwr_invalidate()



def test_roles_operator_member_system(tmp_path, monkeypatch):
    def as_user(u):
        return {**KEY, "X-FedFleet-User": u}
    assert c.get("/whoami", headers=as_user("a@b.c")).json() == {"user": "a@b.c", "role": "operator",
                                                                  "mode": "single-account"}
    roles = tmp_path / "roles.json"
    roles.write_text(json.dumps({"operators": ["Op@Example.com", "service:ci.access"]}))
    monkeypatch.setattr(api, "ROLES_FILE", roles)
    assert c.get("/whoami", headers=as_user("op@example.com")).json()["role"] == "operator"
    assert c.get("/whoami", headers=as_user("service:ci.access")).json()["role"] == "operator"
    assert c.get("/whoami", headers=as_user("member@example.com")).json() == {
        "user": "member@example.com", "role": "member", "mode": "roles"}
    assert c.get("/whoami", headers=KEY).json()["user"] == "system"          # local service, no gateway
    member = as_user("member@example.com")
    for method, path, body in (("post", "/runs", {"name": "m1"}), ("post", "/runs/m1/stop", None),
                               ("post", "/operations/site2", {"action": "start", "confirm": "site2"}),
                               ("post", "/specs/" + "a" * 64 + "/approve", None),
                               ("post", "/joins/aaaaaaaaaaaaaaaa/approve", None),
                               ("post", "/sites/x1/remove", None)):
        r = getattr(c, method)(path, json=body, headers=member)
        assert r.status_code == 403 and "operator role" in r.json()["detail"], (path, r.text)
    assert c.get("/overview", headers=member).status_code == 200            # members see everything
    r = c.post("/specs", json={"spec": {**MLP, "name": "by-member"}}, headers=member)
    assert r.status_code == 201 and r.json()["submitted_by"] == "member@example.com"
    h = r.json()["hash"]
    r = c.post(f"/specs/{h}/approve", headers=as_user("op@example.com"))
    assert r.status_code == 200 and r.json()["decided_by"] == "op@example.com"
    assert c.post(f"/specs/{h}/reject", headers=KEY).json()["decided_by"] == "system"
    # without the origin key the header counts for nothing
    assert c.post("/runs", json={"name": "m2"}, headers={"X-FedFleet-User": "op@example.com"}).status_code == 401
    audit = [json.loads(x) for x in (HOME / "audit.jsonl").read_text().splitlines()]
    assert any(e["path"] == f"/specs/{h}/approve" and e["user"] == "op@example.com" for e in audit)
    assert audit[-1]["path"] == "/runs" and audit[-1]["status"] == 401 and audit[-1]["user"] is None


def test_run_metrics_by_round():
    assert c.get("/metrics/fedfleet-runs-crash").status_code == 401
    assert c.get("/metrics/nope", headers=KEY).status_code == 404
    m = c.get("/metrics/fedfleet-runs-crash", headers=KEY).json()
    rounds = m["rounds"]
    assert [r["round"] for r in rounds] == [1, 2, 4]               # round 0 is the starting model
    assert [r["resumed"] for r in rounds] == [False, False, True]  # the round after the resume is marked
    assert rounds[0]["seconds"] == 29.326 and set(rounds[0]["sites"]) == {"site-0", "site-1", "site-2"}
    totals = [r["cumulative_usd"] for r in rounds]
    assert all(t is not None for t in totals) and totals == sorted(totals)
    assert abs(totals[-1] - sum(r["total_usd"] for r in rounds)) < 1e-7
    # a run in a sub-folder, as /runs names it
    assert c.get("/metrics/fedfleet-runs-e9/a", headers=KEY).status_code == 200


def test_alerts_from_prometheus():
    rules = {"data": {"groups": [{"rules": [
        {"type": "alerting", "name": "FedFleetServiceDown", "state": "inactive", "labels": {"severity": "critical"},
         "annotations": {"summary": "{{ $labels.service }} is not running on the aggregator"}, "alerts": []},
        {"type": "recording", "name": "ignored"},
        {"type": "alerting", "name": "FedFleetCertDue", "state": "firing",
         "annotations": {"summary": "Restart it", "description": "{{ $value | printf \"%.1f\" }} days left"},
         "alerts": [{"state": "firing", "activeAt": "2026-12-10T08:00:00Z", "annotations": {"summary": "Restart it"}}]},
    ]}]}}
    saved = api._prometheus_rules
    try:
        api._prometheus_rules = lambda: rules
        a = c.get("/alerts", headers=KEY).json()
        assert a["firing"] == 1 and [x["name"] for x in a["alerts"]] == ["FedFleetCertDue", "FedFleetServiceDown"]
        assert a["alerts"][1]["summary"] == "service is not running on the aggregator"
        assert a["alerts"][0]["instances"][0]["since"] == "2026-12-10T08:00:00Z"
        assert a["alerts"][0]["description"] == "days left"

        def down():
            raise OSError("connection refused")
        api._prometheus_rules = down
        assert c.get("/alerts", headers=KEY).status_code == 503
    finally:
        api._prometheus_rules = saved


def test_sites_named_from_latest_round_and_rate_card():
    orig = api._flwr_json
    api._flwr_json = lambda *args: ({"nodes": [{"node-id": "300", "status": "online"}, {"node-id": "302", "status": "online"},
                                               {"node-id": "9", "status": "offline"}]}
                                    if args[0] == "supernode" else {"runs": []})
    d = HOME / "fedfleet-runs-named"
    d.mkdir()
    (d / "rounds.jsonl").write_text(json.dumps({"round": 1, "timestamp": 3e9, "sites": [
        {"site": 0, "node": 300}, {"site": 2, "node": 302}]}) + "\n")
    try:
        s = c.get("/sites", headers=KEY).json()
        by_id = {x["node_id"]: x for x in s["sites"]}
        assert by_id["300"]["name"] == "site-0" and by_id["300"]["machine"] == "mac-islamabad"
        assert by_id["302"]["name"] == "site-2" and by_id["302"]["machine"].startswith("azure-b2s")
        assert by_id["9"]["name"] is None and by_id["9"]["machine"] is None   # not in any recent round
    finally:
        api._flwr_json = orig


def test_audit_shows_changes_to_operators_only(tmp_path, monkeypatch):
    roles = tmp_path / "roles.json"
    roles.write_text(json.dumps({"operators": ["op@example.com"]}))
    monkeypatch.setattr(api, "ROLES_FILE", roles)
    op, member = ({**KEY, "X-FedFleet-User": u} for u in ("op@example.com", "member@example.com"))
    c.get("/overview", headers=op)                                     # a read: not listed
    c.post("/runs/never-started/stop", headers=op)                     # a change: listed, whatever its outcome
    assert c.get("/audit", headers=member).status_code == 403
    entries = c.get("/audit", headers=op).json()["entries"]
    assert entries and all(e["method"] != "GET" for e in entries)
    assert entries[0]["path"] == "/runs/never-started/stop" and entries[0]["user"] == "op@example.com"
    assert "client_ip" not in entries[0]


def test_successful_reads_kept_apart_and_rotated(monkeypatch):
    log, reads = api.AUDIT, api.READS
    before = len(log.read_text().splitlines()) if log.exists() else 0
    c.get("/runs", headers=KEY)                                  # a successful read: reads.jsonl
    c.get("/runs/nope", headers=KEY)                             # a failed read: stays in the audit log
    rows = [json.loads(x) for x in log.read_text().splitlines()[before:]]
    assert [(r["path"], r["status"]) for r in rows] == [("/runs/nope", 404)]
    assert json.loads(reads.read_text().splitlines()[-1])["path"] == "/runs"
    monkeypatch.setattr(api, "READS_MAX", 10)                    # rotate on the next read
    for _ in range(5):
        c.get("/status", headers=KEY)
    assert reads.with_name("reads.jsonl.1").exists() and reads.with_name("reads.jsonl.3").exists()
    assert not reads.with_name("reads.jsonl.4").exists()        # three old files kept, no more


def test_unusable_roles_file_fails_closed(tmp_path, monkeypatch):
    roles = tmp_path / "roles.json"
    monkeypatch.setattr(api, "ROLES_FILE", roles)
    op = {**KEY, "X-FedFleet-User": "op@example.com"}
    assert c.get("/whoami", headers=op).json()["role"] == "operator"      # no file: single-account
    for bad in ('{"operators": ["op@example.com"],}', '["op@example.com"]', '{"operators": "op@example.com"}'):
        roles.write_text(bad)                                           # a typo, the wrong shape
        assert c.get("/whoami", headers=op).json()["role"] == "member", bad
        assert c.post("/runs/x/stop", headers=op).status_code == 403
    roles.write_text('{"operators": ["op@example.com"]}')
    roles.chmod(0o000)                                                  # unreadable
    try:
        if not os.access(roles, os.R_OK):                               # (root can read it anyway)
            assert c.get("/whoami", headers=op).json()["role"] == "member"
    finally:
        roles.chmod(0o644)
    assert c.get("/whoami", headers=op).json()["role"] == "operator"      # fixed: operator again


def test_roles_folder_not_searchable_fails_closed(monkeypatch):
    # The live aggregator's /etc/fedfleet was 0700 root: the API (user ubuntu) could not look inside,
    # and Path.exists() raises PermissionError there instead of answering. Simulated here, so the
    # test holds when it runs as root too.
    class Unsearchable(type(api.ROLES_FILE)):
        def exists(self, *a, **k):
            raise PermissionError(13, "Permission denied", str(self))
    monkeypatch.setattr(api, "ROLES_FILE", Unsearchable("/etc/fedfleet-test/roles.json"))
    op = {**KEY, "X-FedFleet-User": "op@example.com"}
    r = c.get("/whoami", headers=op)
    assert r.status_code == 200 and r.json()["role"] == "member"       # no crash; no operator
    assert c.post("/runs/x/stop", headers=op).status_code == 403


def test_run_files_parsed_once_until_they_change(monkeypatch):
    calls = []
    real = api.parse_rows
    monkeypatch.setattr(api, "parse_rows", lambda text: (calls.append(1), real(text))[1])
    api._rows_cache.clear()
    c.get("/overview", headers=KEY)
    first = len(calls)
    assert first > 0
    c.get("/overview", headers=KEY)
    assert len(calls) == first                    # nothing changed: nothing parsed again
    f = HOME / "fedfleet-runs-crash" / "rounds.jsonl"
    with f.open("a") as out:
        out.write('{"round": 99, "timestamp": 1}\n')
    try:
        c.get("/overview", headers=KEY)
        assert len(calls) == first + 1            # only the changed file
    finally:
        f.write_text("".join(f.read_text().splitlines(keepends=True)[:-1]))


def test_flwr_refresher_idle_and_stale_refresh_discarded(monkeypatch):
    asked = []

    def fake(*args):
        asked.append(args)
        return {"runs": [{"run-id": "1", "status": "running"}], "nodes": []}
    monkeypatch.setattr(api, "_flwr_json", fake)
    monkeypatch.setattr(api, "FLWR_CACHE_S", 60.0)
    api._flwr_invalidate()
    monkeypatch.setattr(api, "_last_read", float("-inf"))
    api._flwr_refresh_once()
    assert asked == []                            # nobody reading: no work for the aggregator
    api._flwr_cached("ls")                        # a read: counts as someone looking
    asked.clear()
    api._flwr_refresh_once()
    assert asked == [("ls",), ("supernode", "ls")]
    # A refresh that started before a run was started must not put back the old answer.
    gen = api._flwr_gen
    api._flwr_invalidate()                        # the run started meanwhile
    api._flwr_store(("ls",), {"runs": []}, gen)   # the refresh finishes late
    assert ("ls",) not in api._flwr_cache
    api._flwr_invalidate()


def test_run_unknown_to_flower_finished_elsewhere():
    d = HOME / "fedfleet-runs-moved"
    d.mkdir()
    (d / "rounds.jsonl").write_text(json.dumps({"round": 1, "timestamp": 4e9, "global_acc": 0.5}) + "\n")
    (d / "active_run.json").write_text(json.dumps({"run_id": "999", "request": {"rounds": 1}}))
    runs = {r["run"]: r for r in c.get("/overview", headers=KEY).json()["runs"]}
    assert runs["fedfleet-runs-moved"]["state"] == "finished:elsewhere"
    assert runs["fedfleet-runs-moved"]["stoppable"] is False


def test_service_states_one_call(monkeypatch):
    seen = []

    class R:
        stdout = "active\ninactive\nactive\n"
    monkeypatch.setattr(api.subprocess, "run", lambda cmd, **k: (seen.append(cmd), R())[1])
    assert api._service_states(["a", "b", "c"]) == {"a": "active", "b": "inactive", "c": "active"}
    assert seen == [["systemctl", "is-active", "a", "b", "c"]]

    class Short:
        stdout = "active\n"                       # an answer that does not line up: unknown, not wrong
    monkeypatch.setattr(api.subprocess, "run", lambda cmd, **k: Short())
    assert api._service_states(["a", "b"]) == {"a": "unknown", "b": "unknown"}


def test_flwr_many_requests_one_call(monkeypatch):
    """12 Dec 2026 stress level: 100 users found the cache expired at once and each started its own
    flwr process. Now one call is made and every request gets its answer."""
    import threading as th
    calls = []

    def slow(*args):
        calls.append(args)
        time.sleep(0.3)
        return {"runs": [{"run-id": "7", "status": "running"}]}
    monkeypatch.setattr(api, "_flwr_json", slow)
    monkeypatch.setattr(api, "FLWR_CACHE_S", 60.0)
    api._flwr_invalidate()
    got = []
    ts = [th.Thread(target=lambda: got.append(api._flwr_cached("ls"))) for _ in range(30)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(calls) == 1 and len(got) == 30 and all(g["runs"][0]["run-id"] == "7" for g in got)
    api._flwr_invalidate()


def test_flwr_stale_answer_shown_while_one_refresh_runs(monkeypatch):
    import threading as th
    gate, calls = th.Event(), []

    def slow(*args):
        calls.append(args)
        gate.wait(5)
        return {"runs": [{"run-id": "new"}]}
    monkeypatch.setattr(api, "_flwr_json", slow)
    monkeypatch.setattr(api, "FLWR_CACHE_S", 15.0)
    monkeypatch.setattr(api, "FLWR_STALE_S", 120.0)
    api._flwr_invalidate()
    with api._flwr_cache_lock:
        api._flwr_cache[("ls",)] = (time.monotonic() - 30, {"runs": [{"run-id": "old"}]})
    t0 = time.monotonic()
    answers = [api._flwr_cached("ls")["runs"][0]["run-id"] for _ in range(10)]
    assert answers == ["old"] * 10 and time.monotonic() - t0 < 1   # nobody waited
    gate.set()
    for _ in range(50):
        if api._flwr_cached("ls")["runs"][0]["run-id"] == "new":
            break
        time.sleep(0.05)
    assert len(calls) == 1 and api._flwr_cached("ls")["runs"][0]["run-id"] == "new"
    api._flwr_invalidate()


def test_flwr_failed_call_fails_its_waiters_and_fresh_still_asks(monkeypatch):
    import threading as th
    calls = []

    def broken(*args):
        calls.append(args)
        time.sleep(0.2)
        raise ValueError("flwr crashed")
    monkeypatch.setattr(api, "_flwr_json", broken)
    api._flwr_invalidate()
    errors = []

    def ask():
        try:
            api._flwr_cached("ls")
        except Exception as e:
            errors.append(type(e).__name__)
    ts = [th.Thread(target=ask) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(calls) == 1 and len(errors) == 5 and ("ls",) not in api._flwr_inflight
    monkeypatch.setattr(api, "_flwr_json", lambda *a: {"runs": []})
    assert api._flwr_cached("ls", fresh=True) == {"runs": []}      # decisions always ask Flower
    api._flwr_invalidate()


def test_shared_answers_built_once_for_many_callers(monkeypatch):
    import threading as th
    builds = []

    def slow_rules():
        builds.append(1)
        time.sleep(0.3)
        return {"data": {"groups": []}}
    monkeypatch.setattr(api, "_prometheus_rules", slow_rules)
    monkeypatch.setattr(api, "SHARED_S", 2.0)
    api._flwr_invalidate()
    got = []
    ts = [th.Thread(target=lambda: got.append(api.alerts())) for _ in range(50)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(builds) == 1 and len(got) == 50 and all(g == {"alerts": [], "firing": 0} for g in got)
    api.alerts()
    assert len(builds) == 1                       # still shared within 2 s
    api._flwr_invalidate()                        # a run started or stopped: build afresh
    api.alerts()
    assert len(builds) == 2
    api._flwr_invalidate()


def test_shared_answers_never_keep_errors(monkeypatch):
    from fastapi import HTTPException
    calls = []

    def down():
        calls.append(1)
        raise RuntimeError("prometheus down")
    monkeypatch.setattr(api, "_prometheus_rules", down)
    monkeypatch.setattr(api, "SHARED_S", 2.0)
    api._flwr_invalidate()
    for _ in range(3):
        try:
            api.alerts()
        except HTTPException as e:
            assert e.status_code == 503
    assert len(calls) == 3 and "alerts" not in api._shared_cache and not api._shared_inflight
    api._flwr_invalidate()
