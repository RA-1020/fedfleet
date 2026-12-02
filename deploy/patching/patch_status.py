"""What patching has left to do on this machine (task 15.6), for the exporter and the alerts.

    sudo python3 deploy/patching/patch_status.py [--out /var/lib/fedfleet/patch-status.json]

Run as root by fedfleet-patch-status.timer (hourly). It only reads: whether a reboot is pending
(/var/run/reboot-required, or needrestart's kernel check), which services still run old library
code (`needrestart -b`), and how many security updates are waiting (Ubuntu's apt-check). The
result is written atomically as JSON, readable by the exporter, which runs unprivileged.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

REBOOT_FLAG = Path("/var/run/reboot-required")
APT_CHECK = Path("/usr/lib/update-notifier/apt-check")


def parse_needrestart(text: str) -> tuple[list[str], int | None]:
    """Services listed for restart and the kernel status from `needrestart -b`.

    Kernel status (NEEDRESTART-KSTA): 1 = running the newest kernel, 2 or 3 = a newer one is
    installed and needs a reboot, 0 = unknown."""
    services, ksta = [], None
    for line in text.splitlines():
        key, _, value = line.partition(":")
        value = value.strip()
        if key == "NEEDRESTART-SVC" and value:
            services.append(value.removesuffix(".service"))
        elif key == "NEEDRESTART-KSTA" and value.isdigit():
            ksta = int(value)
    return sorted(set(services)), ksta


def parse_apt_check(stderr: str) -> int | None:
    """Security updates waiting, from apt-check's "<updates>;<security updates>" on stderr."""
    try:
        return int(stderr.strip().split(";")[1])
    except (IndexError, ValueError):
        return None


def status(run=subprocess.run, now: float | None = None, reboot_flag: Path = REBOOT_FLAG) -> dict:
    now = time.time() if now is None else now
    services, ksta = [], None
    try:
        r = run(["needrestart", "-b", "-r", "l"], capture_output=True, text=True, timeout=120)
        services, ksta = parse_needrestart(r.stdout)
    except (OSError, subprocess.SubprocessError):
        pass
    security = None
    try:
        r = run([str(APT_CHECK)], capture_output=True, text=True, timeout=120)
        security = parse_apt_check(r.stderr)
    except (OSError, subprocess.SubprocessError):
        pass
    flag = reboot_flag.exists()
    since = reboot_flag.stat().st_mtime if flag else None
    return {
        "checked": now,
        "reboot_required": bool(flag or (ksta is not None and ksta > 1)),
        "reboot_required_since": since,
        "restart_pending": services,
        "security_updates": security,
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default="/var/lib/fedfleet/patch-status.json")
    a = p.parse_args()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(status(), indent=2) + "\n")
    os.chmod(tmp, 0o644)
    tmp.replace(out)
    print(out.read_text(), end="")


if __name__ == "__main__":
    main()
