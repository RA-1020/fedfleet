"""Network perimeters as code (task 7.9): compare the live firewalls with the copies in git.

    python scripts/perimeter_check.py            # check; exit 1 if anything differs
    python scripts/perimeter_check.py --update   # write the live rules into deploy/perimeter/

Read-only on the live side: it runs `sudo iptables -S INPUT` and reads /etc/iptables/rules.v4 on
the aggregator over SSH, and lists the Azure NSG's rules with the az CLI. It never changes a rule.

Checked:
  1. Oracle host firewall: the static INPUT rules (live) must equal deploy/perimeter/oracle-input.rules.
     Chains that k3s (KUBE-*) and Tailscale (ts-input) insert at run time are left out: they are
     managed by those programs, not by us.
  2. The same rules in /etc/iptables/rules.v4, so that a reboot restores them.
  3. Azure NSG fedfleet-site2-nsg: its own rules must equal deploy/perimeter/azure-nsg.json
     (Azure's default rules, priority 65000 and up, are left out). The rule tailscale-peer-relay
     is expected to allow exactly the aggregator's public address and this Mac's current one,
     because scripts/cloud_up.sh points it at the Mac each time; it is checked against both
     addresses as read now, so it is OK while it follows the Mac and DIFF once the Mac has moved.
The tailnet policy (deploy/tailscale/policy.hujson) is checked by Tailscale's own tests on save.
The Oracle security list is not checked here; see deploy/perimeter/README.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "deploy" / "perimeter"
ORACLE_FILE = DIR / "oracle-input.rules"
NSG_FILE = DIR / "azure-nsg.json"
AGG = "ubuntu@100.69.230.89"
RG, NSG = "fedfleet-rg", "fedfleet-site2-nsg"
RUNTIME = ("KUBE-", "ts-input")      # jumps added by k3s and tailscaled
FOLLOWS = "tailscale-peer-relay"     # its sources follow this Mac's public address (cloud_up.sh)
FOLLOWS_LABEL = "aggregator + this Mac (follows the Mac; set by scripts/cloud_up.sh)"


def static_input_rules(text: str) -> list[str]:
    """The -A INPUT rules we own, in order, from `iptables -S INPUT` or a rules.v4 file."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("-A INPUT ") or any(m in line for m in RUNTIME):
            continue
        out.append(line)
    return out


def _source(r: dict, expected: dict | None = None) -> str:
    """The rule's sources. Specific addresses (the owner's and the servers' public IPs) are kept
    out of git: they are stored as a count and a short SHA-256, which still changes when they do.
    For a rule named in `expected` (name -> the set of prefixes it should allow now), a match is
    stored as FOLLOWS_LABEL instead, so the file does not change each time the Mac moves."""
    prefixes = [r["sourceAddressPrefix"]] if r.get("sourceAddressPrefix") else sorted(r.get("sourceAddressPrefixes") or [])
    want = (expected or {}).get(r["name"])
    if want is not None and set(prefixes) == want:
        return FOLLOWS_LABEL
    if all(p in ("*", "Internet", "VirtualNetwork", "AzureLoadBalancer") for p in prefixes):
        return ",".join(prefixes)
    digest = hashlib.sha256(",".join(prefixes).encode()).hexdigest()[:16]
    return f"{len(prefixes)} address(es), sha256 {digest}"


def nsg_rules(rules: list[dict], expected: dict | None = None) -> list[dict]:
    """An NSG's own rules, reduced to the fields that decide what gets in, sorted by priority."""
    keep = []
    for r in rules:
        src = _source(r, expected)
        dport = r.get("destinationPortRange") or ",".join(sorted(r.get("destinationPortRanges") or []))
        keep.append({"name": r["name"], "priority": r["priority"], "direction": r["direction"],
                     "access": r["access"], "protocol": r["protocol"], "source": src, "dport": dport})
    return sorted(keep, key=lambda r: (r["direction"], r["priority"]))


def diff_lines(want: list[str], have: list[str]) -> list[str]:
    if want == have:
        return []
    out = [f"  missing: {w}" for w in want if w not in have]
    out += [f"  extra:   {h}" for h in have if h not in want]
    if not out:
        out = ["  same rules, different order"]
    return out


def _run(cmd: list[str]) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


IPV4 = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


def mac_public_ip(netcheck: str) -> str | None:
    """This Mac's public IPv4 from `tailscale netcheck`, read the same way cloud_up.sh reads it."""
    m = re.search(r"^\s*\* IPv4: yes, (\d+\.\d+\.\d+\.\d+):\d+", netcheck, re.M)
    return m.group(1) if m else None


def follow_expectation() -> dict:
    """What tailscale-peer-relay should allow right now: the aggregator and this Mac, each /32.
    The aggregator's public address comes from AGG_PUBLIC_IP or from the aggregator itself; it
    is never written to the repository. Empty if either address cannot be read."""
    agg = os.environ.get("AGG_PUBLIC_IP") or _run(
        ["ssh", AGG, "curl -s -4 -m 10 https://ifconfig.me"]).strip()   # curl's own agent: plain text
    try:
        mac = mac_public_ip(_run(["tailscale", "netcheck"]))
    except (OSError, subprocess.CalledProcessError):
        mac = None
    if not (IPV4.match(agg or "") and mac):
        print("note: could not read the aggregator's or this Mac's public address; "
              f"{FOLLOWS} is compared by its hash only")
        return {}
    return {FOLLOWS: {f"{agg}/32", f"{mac}/32"}}


def live() -> tuple[list[str], list[str], list[dict], bool]:
    running = static_input_rules(_run(["ssh", AGG, "sudo iptables -S INPUT"]))
    saved = static_input_rules(_run(["ssh", AGG, "sudo cat /etc/iptables/rules.v4"]))
    expected = follow_expectation()
    nsg = nsg_rules(json.loads(_run(["az", "network", "nsg", "rule", "list", "-g", RG,
                                     "--nsg-name", NSG, "-o", "json"])), expected)
    return running, saved, nsg, bool(expected)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--update", action="store_true", help="write the live rules into deploy/perimeter/")
    a = p.parse_args()
    running, saved, nsg, addresses_known = live()
    if a.update:
        ORACLE_FILE.write_text("\n".join(running) + "\n")
        NSG_FILE.write_text(json.dumps(nsg, indent=2) + "\n")
        print(f"wrote {ORACLE_FILE.relative_to(ROOT)} ({len(running)} rules) and "
              f"{NSG_FILE.relative_to(ROOT)} ({len(nsg)} NSG rules); review with git diff")
        return 0
    want_oracle = static_input_rules(ORACLE_FILE.read_text())
    want_nsg = json.loads(NSG_FILE.read_text())
    problems = 0
    for label, d in (("Oracle firewall, running", diff_lines(want_oracle, running)),
                     ("Oracle firewall, saved in rules.v4", diff_lines(want_oracle, saved)),
                     ("Azure NSG " + NSG, diff_lines([json.dumps(r, sort_keys=True) for r in want_nsg],
                                                     [json.dumps(r, sort_keys=True) for r in nsg]))):
        print(f"{'OK  ' if not d else 'DIFF'} {label}")
        for line in d:
            print(line)
        problems += bool(d)
        if d and addresses_known and label.startswith("Azure") and any(FOLLOWS in line for line in d):
            print(f"  ({FOLLOWS} no longer matches the aggregator and this Mac: "
                  "run scripts/cloud_up.sh, which points it at the Mac's current address)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
