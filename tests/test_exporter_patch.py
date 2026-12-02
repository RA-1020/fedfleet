"""Patch status (15.6): the status script's parsers and the exporter's gauges."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy" / "monitoring"))
sys.path.insert(0, str(ROOT / "deploy" / "patching"))
import fedfleet_exporter as ex  # noqa: E402
import patch_status as ps  # noqa: E402

NEEDRESTART = """NEEDRESTART-VER: 3.6
NEEDRESTART-KCUR: 6.8.0-1030-oracle
NEEDRESTART-KEXP: 6.8.0-1031-oracle
NEEDRESTART-KSTA: 3
NEEDRESTART-SVC: fedfleet-superlink.service
NEEDRESTART-SVC: fedfleet-control-api.service
NEEDRESTART-SVC: fedfleet-superlink.service
"""


def test_needrestart_batch_output_parsed():
    services, ksta = ps.parse_needrestart(NEEDRESTART)
    assert services == ["fedfleet-control-api", "fedfleet-superlink"] and ksta == 3
    assert ps.parse_needrestart("NEEDRESTART-VER: 3.6\nNEEDRESTART-KSTA: 1\n") == ([], 1)


def test_apt_check_parsed():
    assert ps.parse_apt_check("12;3") == 3
    assert ps.parse_apt_check("") is None


def test_status_combines_sources(tmp_path):
    def run(cmd, **kw):
        if cmd[0] == "needrestart":
            return subprocess.CompletedProcess(cmd, 0, NEEDRESTART, "")
        return subprocess.CompletedProcess(cmd, 0, "", "5;0")
    st = ps.status(run=run, now=100.0, reboot_flag=tmp_path / "absent")
    assert st["reboot_required"] is True                 # from the kernel status alone
    assert st["restart_pending"] == ["fedfleet-control-api", "fedfleet-superlink"]
    assert st["security_updates"] == 0 and st["checked"] == 100.0


def test_status_survives_missing_tools(tmp_path):
    def run(cmd, **kw):
        raise FileNotFoundError(cmd[0])
    flag = tmp_path / "reboot-required"
    flag.write_text("*** System restart required ***\n")
    st = ps.status(run=run, now=1.0, reboot_flag=flag)
    assert st["reboot_required"] is True and st["restart_pending"] == [] and st["security_updates"] is None


def test_exporter_gauges(tmp_path):
    f = tmp_path / "patch-status.json"
    f.write_text(json.dumps({"checked": 1000.0, "reboot_required": False,
                             "restart_pending": ["fedfleet-superlink"], "security_updates": 2}))
    text = ex.patch_text(f, now=1600.0)
    assert "fedfleet_host_patch_status_age_seconds 600.0" in text
    assert "fedfleet_host_reboot_required 0.0" in text
    assert "fedfleet_host_restart_pending 1.0" in text
    assert 'fedfleet_host_service_restart_pending{service="fedfleet-superlink"} 1.0' in text
    assert "fedfleet_host_security_updates_pending 2.0" in text
    assert text.count("# TYPE fedfleet_host_service_restart_pending gauge") == 1


def test_exporter_nothing_without_file(tmp_path):
    assert ex.patch_text(tmp_path / "absent") == ""
