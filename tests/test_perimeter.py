"""scripts/perimeter_check.py on the rules captured from the aggregator on 1 Dec 2026 (plus 9101, 2 Dec;
port 22 removed 8 Dec)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import perimeter_check as pc  # noqa: E402

LIVE = """-P INPUT ACCEPT
-A INPUT -m comment --comment "kube-router netpol - 4IA2OSFRMVNDXBVV" -j KUBE-ROUTER-INPUT
-A INPUT -j KUBE-FIREWALL
-A INPUT -j ts-input
-A INPUT -i tailscale0 -j ACCEPT
-A INPUT -m state --state RELATED,ESTABLISHED -j ACCEPT
-A INPUT -p icmp -j ACCEPT
-A INPUT -i lo -j ACCEPT
-A INPUT -s 10.42.0.0/16 -p tcp -m tcp --dport 6443 -j ACCEPT
-A INPUT -s 10.42.0.0/16 -p tcp -m tcp --dport 9101 -j ACCEPT
-A INPUT -j REJECT --reject-with icmp-host-prohibited
"""


def test_runtime_chains_left_out_and_file_matches_live():
    assert pc.static_input_rules(LIVE) == pc.static_input_rules(pc.ORACLE_FILE.read_text())


def test_public_ssh_rule_coming_back_is_reported():
    want = pc.static_input_rules(pc.ORACLE_FILE.read_text())
    ssh = "-A INPUT -p tcp -m state --state NEW -m tcp --dport 22 -j ACCEPT"
    assert not any("dport 22" in r for r in want)
    d = pc.diff_lines(want, want[:4] + [ssh] + want[4:])
    assert len(d) == 1 and "extra" in d[0] and "dport 22" in d[0]


def test_missing_rule_reported():
    want = pc.static_input_rules(pc.ORACLE_FILE.read_text())
    have = [r for r in want if "6443" not in r]
    d = pc.diff_lines(want, have)
    assert len(d) == 1 and "missing" in d[0] and "6443" in d[0]


def test_order_change_reported():
    want = pc.static_input_rules(pc.ORACLE_FILE.read_text())
    assert pc.diff_lines(want, [want[-1]] + want[:-1]) == ["  same rules, different order"]


def test_nsg_reduced_and_sorted():
    rules = [{"name": "b", "priority": 310, "direction": "Inbound", "access": "Allow", "protocol": "Tcp",
              "sourceAddressPrefix": None, "sourceAddressPrefixes": ["10.0.0.0/8", "100.64.0.0/10"],
              "destinationPortRange": "22", "etag": "x"},
             {"name": "a", "priority": 300, "direction": "Inbound", "access": "Allow", "protocol": "Udp",
              "sourceAddressPrefix": "*", "destinationPortRange": "40000"}]
    out = pc.nsg_rules(rules)
    assert [r["name"] for r in out] == ["a", "b"]
    assert out[0]["source"] == "*"
    assert out[1]["source"].startswith("2 address(es), sha256 ") and "10.0.0.0" not in out[1]["source"]
    assert "etag" not in out[1]
    swapped = dict(rules[0], sourceAddressPrefixes=["100.64.0.0/10", "10.0.0.0/8"])
    assert pc.nsg_rules([swapped])[0]["source"] == out[1]["source"]       # order does not matter


RELAY = {"name": "tailscale-peer-relay", "priority": 300, "direction": "Inbound", "access": "Allow",
         "protocol": "Udp", "sourceAddressPrefix": None,
         "sourceAddressPrefixes": ["192.0.2.10/32", "198.51.100.7/32"], "destinationPortRange": "40000"}


def test_relay_rule_following_the_mac_matches_the_file():
    expected = {pc.FOLLOWS: {"198.51.100.7/32", "192.0.2.10/32"}}
    have = pc.nsg_rules([RELAY], expected)
    assert have == json.loads(pc.NSG_FILE.read_text())


def test_relay_rule_left_behind_by_the_mac_is_a_diff_without_addresses():
    expected = {pc.FOLLOWS: {"192.0.2.10/32", "203.0.113.5/32"}}      # the Mac has moved
    src = pc.nsg_rules([RELAY], expected)[0]["source"]
    assert src.startswith("2 address(es), sha256 ") and "198.51" not in src
    assert pc.nsg_rules([RELAY])[0]["source"] == src                     # same when addresses unknown


def test_mac_public_ip_read_like_cloud_up():
    out = "Report:\n\t* UDP: true\n\t* IPv4: yes, 203.0.113.5:41641\n\t* IPv6: no\n"
    assert pc.mac_public_ip(out) == "203.0.113.5"
    assert pc.mac_public_ip("Report:\n\t* IPv4: (no addr found)\n") is None
