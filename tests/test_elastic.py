"""The elasticity controller, with a fake Azure and a fake aggregator."""
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy" / "elastic"))
import fedfleet_elastic as el  # noqa: E402


class FakeAzure:
    def __init__(self, power="deallocated"):
        self.p, self.calls, self.fail = power, [], False

    def power(self):
        if self.fail:
            raise OSError("azure down")
        return self.p

    def start(self):
        self.calls.append("start"); self.p = "starting"; return 202

    def deallocate(self):
        self.calls.append("deallocate"); self.p = "deallocating"; return 202


class World:
    def __init__(self, online=2, active=False):
        self.online, self.active, self.posted, self.answer = online, active, [], (202, '{"run_id":"9"}')

    def post(self, body):
        self.posted.append(body); return self.answer


def make(tmp_path, power="deallocated", online=2, active=False, **kw):
    az, w = FakeAzure(power), World(online, active)
    c = el.Controller(az, tmp_path, online=lambda: w.online, active=lambda: w.active, post=w.post,
                      idle_s=600, queue_timeout_s=900, budget_min=180, **kw)
    return c, az, w


def queue(tmp_path, name="q", need=3, at=1000.0):
    (tmp_path / "queue").mkdir(exist_ok=True)
    (tmp_path / "queue" / f"{name}.json").write_text(json.dumps(
        {"queued_at": at, "request": {"name": name, "rounds": 3, "min_nodes": need, "wait_for_sites": False}}))


def events(tmp_path):
    return [json.loads(l)["event"] for l in (tmp_path / "events.jsonl").read_text().splitlines()]


def test_full_cycle_scale_out_dispatch_scale_in(tmp_path):
    c, az, w = make(tmp_path)
    queue(tmp_path)
    c.tick(1000)                                   # 2 online, run needs 3, VM off -> start it
    assert az.calls == ["start"] and c.st["started_by_controller"]
    az.p = "running"; c.tick(1060)                 # booting, site not yet registered
    assert w.posted == []
    w.online = 3; c.tick(1120)                     # site 2 online -> submit the run
    assert w.posted[0]["name"] == "q" and not list((tmp_path / "queue").glob("*.json"))
    w.active = True
    for t in range(1140, 1500, 20):
        c.tick(t)                                  # run in progress: never scale in
    assert az.calls == ["start"]
    w.active = False
    c.tick(1500); c.tick(1480 + 590)               # idle since the last busy tick (1480), not 10 min yet
    assert az.calls == ["start"]
    c.tick(1480 + 610)                             # 10 min idle -> deallocate
    assert az.calls == ["start", "deallocate"] and not c.st["started_by_controller"]
    assert events(tmp_path) == ["vm_power", "scale_out", "vm_power", "run_dispatched", "scale_in"]


def test_vm_started_by_a_person_is_never_stopped(tmp_path):
    c, az, w = make(tmp_path, power="running", online=3)
    for t in range(1000, 5000, 20):
        c.tick(t)
    assert az.calls == []
    assert c.st["vm_minutes_today"] > 60            # but its minutes are counted


def test_budget_blocks_scale_out(tmp_path):
    c, az, w = make(tmp_path)
    c.st["minutes"] = {el.utc_day(1000): 180.0}
    queue(tmp_path)
    c.tick(1000); c.tick(1020)
    assert az.calls == [] and events(tmp_path).count("scale_out_refused_budget") == 1


def test_queue_timeout_and_refusal_move_entries_to_failed(tmp_path):
    c, az, w = make(tmp_path, power="running", online=1)
    queue(tmp_path, "old", at=0.0)
    c.tick(1000)
    assert (tmp_path / "queue" / "failed" / "old.json").exists() and w.posted == []
    w.online = 3; w.answer = (409, "run folder fedfleet-runs-new already exists")
    queue(tmp_path, "new", at=990.0)
    c.tick(1020)
    assert (tmp_path / "queue" / "failed" / "new.json").exists()
    assert "run_refused" in events(tmp_path)


def test_too_few_sites_answer_keeps_the_entry(tmp_path):
    c, az, w = make(tmp_path, power="running", online=3)
    w.answer = (409, "only 2 site(s) online, and this run needs 3")
    queue(tmp_path)
    c.tick(1000)
    assert (tmp_path / "queue" / "q.json").exists()


def test_azure_unreachable_changes_nothing(tmp_path):
    c, az, w = make(tmp_path)
    az.fail = True
    queue(tmp_path)
    c.tick(1000)
    assert az.calls == [] and w.posted == []


def test_no_dispatch_while_a_run_is_active(tmp_path):
    c, az, w = make(tmp_path, power="running", online=3, active=True)
    queue(tmp_path)
    c.tick(1000)
    assert w.posted == []


def test_azure_rest_calls(tmp_path):
    seen = []

    class Resp(io.BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def opener(req, timeout=60):
        seen.append((req.get_method(), req.full_url))
        if "oauth2" in req.full_url:
            return Resp(json.dumps({"access_token": "tok", "expires_in": 3600}).encode())
        if req.full_url.split("?")[0].endswith("/instanceView"):
            assert req.headers["Authorization"] == "Bearer tok"
            return Resp(json.dumps({"statuses": [{"code": "ProvisioningState/succeeded"},
                                                 {"code": "PowerState/deallocated"}]}).encode())
        r = Resp(b""); r.status = 202; return r

    az = el.Azure({"appId": "a", "password": "p", "tenant": "t"}, "sub", "rg", "vm", opener=opener)
    assert az.power() == "deallocated" and az.start() == 202 and az.deallocate() == 202
    paths = [u.split("?")[0] for _, u in seen]
    assert paths[0] == "https://login.microsoftonline.com/t/oauth2/v2.0/token"
    assert paths[1:] == [f"https://management.azure.com/subscriptions/sub/resourceGroups/rg/providers/"
                         f"Microsoft.Compute/virtualMachines/vm/{a}" for a in ("instanceView", "start", "deallocate")]
    assert sum("oauth2" in u for _, u in seen) == 1   # token reused


def test_site_that_never_joins_is_flagged_once(tmp_path):
    # 25 Nov: the VM booted but site 2's service could not start flower-superexec.
    c, az, w = make(tmp_path)
    queue(tmp_path)
    c.tick(1000)                                   # scale out
    az.p = "running"; c.tick(1060)                 # up, site missing
    for t in range(1080, 1060 + el.JOIN_GRACE_S, 20):
        c.tick(t)
    assert "site_not_joined" not in events(tmp_path)
    for t in range(1060 + el.JOIN_GRACE_S, 1060 + el.JOIN_GRACE_S + 200, 20):
        c.tick(t)
    assert events(tmp_path).count("site_not_joined") == 1 and c.st["site_not_joined"]
    w.online = 3; c.tick(1600)                     # site fixed (within the queue timeout): the run goes out
    assert w.posted and events(tmp_path)[-1] == "run_dispatched"


def test_hold_hands_a_controller_started_vm_to_the_person(tmp_path):
    # 26 Nov: cloud_up.sh found the controller's VM still running and used it by hand; without a
    # hand-over the controller could have deallocated it 10 min later.
    c, az, w = make(tmp_path)
    queue(tmp_path)
    c.tick(1000); az.p = "running"; w.online = 3; c.tick(1060)       # scale out, dispatch
    assert c.st["started_by_controller"]
    (tmp_path / "hold").touch()                                        # cloud_up.sh
    for t in range(1080, 4000, 20):
        c.tick(t)
    assert az.calls == ["start"] and "handed_to_person" in events(tmp_path)


# --- capacity strategies (8.6): strategy.json and schedule.json -----------------------------

def test_strategy_overrides_idle_time_within_bounds(tmp_path):
    c, az, w = make(tmp_path, power="running", online=3)
    c.st["started_by_controller"] = True; c.st["started_at"] = 1000; c.st["last_busy"] = 1000
    (tmp_path / "strategy.json").write_text(json.dumps({"idle_s": 120}))
    c.tick(1100)                                   # 100 s idle < 120: keep
    assert az.calls == []
    c.tick(1125)                                   # 125 s idle >= 120: deallocate
    assert az.calls == ["deallocate"]
    (tmp_path / "strategy.json").write_text(json.dumps({"idle_s": 5, "budget_min": 99999}))
    assert c.strategy() == (60.0, 360.0)           # clamped: at least 60 s idle, at most 6 h budget


def test_lead_starts_vm_before_scheduled_request(tmp_path):
    c, az, w = make(tmp_path, online=2)
    (tmp_path / "schedule.json").write_text(json.dumps({"lead_s": 120, "at": [2000, 2600]}))
    c.tick(1850)                                   # 150 s before: too early
    assert az.calls == []
    c.tick(1885)                                   # 115 s before: start ahead of the request
    assert az.calls == ["start"] and c.st["started_by_controller"]
    assert events(tmp_path)[-1] == "scale_out_lead"


def test_lead_keeps_vm_up_for_next_scheduled_request(tmp_path):
    c, az, w = make(tmp_path, power="running", online=3)
    c.st.update(started_by_controller=True, started_at=1000, last_busy=1000)
    (tmp_path / "strategy.json").write_text(json.dumps({"idle_s": 120}))
    (tmp_path / "schedule.json").write_text(json.dumps({"lead_s": 120, "at": [1400]}))
    c.tick(1300)                                   # idle 300 s, but a request is 100 s away: keep
    assert az.calls == []
    c.tick(1500)                                   # request time passed long ago (>60 s): may scale in
    assert az.calls == ["deallocate"]


def test_lead_respects_hold_and_budget(tmp_path):
    c, az, w = make(tmp_path, online=2)
    (tmp_path / "schedule.json").write_text(json.dumps({"lead_s": 120, "at": [2000]}))
    (tmp_path / "hold").write_text("")
    c.tick(1950)
    assert az.calls == []                          # a person holds the VM: hands off
    (tmp_path / "hold").unlink()
    c.st["minutes"] = {el.utc_day(1950): 500.0}
    c.tick(1960)
    assert az.calls == [] and events(tmp_path)[-1] == "scale_out_refused_budget"


def test_no_schedule_means_lag_as_before(tmp_path):
    c, az, w = make(tmp_path, online=2)
    (tmp_path / "schedule.json").write_text("not json")
    c.tick(1000)
    assert az.calls == []                          # nothing queued, no valid schedule: no start


def command(tmp_path, action, at=1000.0):
    (tmp_path / "command.json").write_text(json.dumps({"action": action, "at": at}))


def test_console_start_is_the_controllers_and_scales_in_when_idle(tmp_path):
    c, az, w = make(tmp_path, online=2)
    command(tmp_path, "start")
    c.tick(1000)
    assert az.calls == ["start"] and c.st["started_by_controller"]
    assert not (tmp_path / "command.json").exists() and "console_start" in events(tmp_path)
    az.p = "running"
    c.tick(1000 + 590)
    assert az.calls == ["start"]
    c.tick(1000 + 610)                             # idle 10 min with nothing queued -> off again
    assert az.calls == ["start", "deallocate"]


def test_console_start_respects_budget_and_age(tmp_path):
    c, az, w = make(tmp_path)
    c.st["minutes"] = {el.utc_day(1000): 180.0}
    command(tmp_path, "start")
    c.tick(1000)
    assert az.calls == [] and "console_start_refused" in events(tmp_path)
    c.st["minutes"] = {}
    command(tmp_path, "start", at=0.0)             # 1000 s old: dropped
    c.tick(1001)
    assert az.calls == [] and "console_command_dropped" in events(tmp_path)


def test_console_stop_never_during_a_run_or_a_hold(tmp_path):
    c, az, w = make(tmp_path, power="running", online=3, active=True)
    command(tmp_path, "stop")
    c.tick(1000)
    assert az.calls == []
    w.active = False
    (tmp_path / "hold").write_text("")
    command(tmp_path, "stop", at=1020)
    c.tick(1020)
    assert az.calls == []
    (tmp_path / "hold").unlink()
    command(tmp_path, "stop", at=1040)
    c.tick(1040)
    assert az.calls == ["deallocate"] and not c.st["started_by_controller"]
    assert events(tmp_path).count("console_stop_refused") == 2 and "console_stop" in events(tmp_path)


def test_queued_run_waits_when_another_run_started_in_between(tmp_path):
    c, az, w = make(tmp_path, power="running", online=3)
    queue(tmp_path)
    w.answer = (409, '{"detail":"run fedfleet-runs-x is in progress; FedFleet runs one at a time"}')
    c.tick(1000)
    assert list((tmp_path / "queue").glob("*.json")) and not list((tmp_path / "queue" / "failed").glob("*"))
    w.answer = (202, '{"run_id":"9"}')
    c.tick(1020)
    assert not list((tmp_path / "queue").glob("*.json"))
