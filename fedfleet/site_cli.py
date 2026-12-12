"""The site owner's tool: this site's datasets and the models it agrees to train.

    python -m fedfleet.site_cli init --name hospital-a       # also makes this site's key pair
    python -m fedfleet.site_cli setup --kit kit.json         # after the operator approves the join
    python -m fedfleet.site_cli add-dataset xray /data/xray --format image-folder
    python -m fedfleet.site_cli review model.json      # what the model is, its size and hash
    python -m fedfleet.site_cli approve model.json     # shows the same, then asks
    python -m fedfleet.site_cli revoke <hash>
    python -m fedfleet.site_cli privacy --min-noise 1.0 --dp-mode local --max-epsilon 10
    python -m fedfleet.site_cli privacy --clear
    python -m fedfleet.site_cli show

Everything is kept in this machine's policy file (fedfleet/site_policy.py; --policy to use
another path) and the folder it is in. Nothing here contacts the aggregator: approving is the
site's own decision, made on the site. Get a model's description (JSON) from the FedFleet console.

Joining: init makes the site's identity key pair next to the policy file and prints the public
key and its fingerprint; send the key to a FedFleet operator, who adds the site in the console
and checks the fingerprint with you (public-key prints it again); the private key never leaves
this machine. The operator approves and the console gives a startup kit; setup checks it and writes the CA
certificate and a start script, then prints the two commands to run: tailscale up (once, with
the kit's one-time key) and the start script. A joined site trains only described models on its
own datasets unless it was initialised with --allow-builtin.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import json
import os
import shlex
import time

from fedfleet import site_policy as sp
from fedfleet.spec import SpecError, check

KIT_FORMAT = "fedfleet-startup-kit/1"


def _make_key(folder: Path, name: str) -> str:
    """This site's identity: NIST P-384, OpenSSH format, as Flower's SuperNode auth uses."""
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    priv, pub = folder / "site.key", folder / "site.pub"
    if not priv.exists():
        key = ec.generate_private_key(ec.SECP384R1())
        fd = os.open(priv, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.OpenSSH, ser.NoEncryption()))
        line = key.public_key().public_bytes(ser.Encoding.OpenSSH, ser.PublicFormat.OpenSSH).decode()
        pub.write_text(f"{line} {name}\n")
    return pub.read_text().strip()


def _fingerprint(pub_line: str) -> str:
    """SHA-256 of the key, as the control API and the Sites page show it (SHA256:..., no padding)."""
    import base64
    import hashlib
    blob = base64.b64decode(pub_line.split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def _review(info: dict) -> None:
    s = info["spec"]
    print(f"model      {s['name']}")
    print(f"hash       {info['hash']}")
    print(f"input      {s['input']}   classes {', '.join(s['classes'])}")
    print(f"size       {info['params']:,} parameters ({info['update_bytes']:,} bytes sent per round)")
    print("layers")
    for row in info["layers"]:
        print(f"  {row['layer']:>2}  {row['type']:<16} -> {str(row['out_shape']):<16} {row['params']:>10,}")


def _setup(path: Path, policy: dict, kit_path: Path, port: int | None = None) -> int:
    """Check a startup kit against this site, write the CA and a start script."""
    kit = json.loads(kit_path.read_text())
    folder = path.parent
    if kit.get("format") != KIT_FORMAT:
        print("this is not a FedFleet startup kit")
        return 1
    if kit.get("site") != policy.get("site"):
        print(f"this kit is for site {kit.get('site')!r}, but this site is {policy.get('site')!r}")
        return 1
    pub = folder / "site.pub"
    if not pub.exists():
        print("no site key here: run init on this machine first")
        return 1
    mine = _fingerprint(pub.read_text())
    if kit.get("fingerprint") != mine:
        print("this kit was issued for a different key than this site's; ask for a new one")
        return 1
    if not str(kit.get("ca_pem", "")).startswith("-----BEGIN CERTIFICATE-----"):
        print("the kit has no CA certificate")
        return 1
    (folder / "ca.pem").write_text(kit["ca_pem"])
    node_cfg = f'policy-path="{path}"'
    start = folder / "run-site.sh"
    if port is not None and not 1024 <= port <= 65535:
        print("--port must be between 1024 and 65535")
        return 1
    start.write_text("#!/usr/bin/env bash\n"
                     "# FedFleet site " + policy["site"] + ": written by site_cli setup.\n"
                     "set -euo pipefail\n"
                     "export FLWR_DISABLE_RUNTIME_DEPENDENCY_INSTALLATION=1\n"
                     f"export FLWR_HOME={shlex.quote(str(folder / 'flwr'))}\n"
                     f"PORT=\"${{FEDFLEET_SITE_PORT:-{port or ''}}}\"\n"
                     "exec flower-supernode ${PORT:+--port \"$PORT\"}"
                     f" --superlink {shlex.quote(kit['superlink'])}"
                     f" --root-certificates {shlex.quote(str(folder / 'ca.pem'))}"
                     f" --auth-supernode-private-key {shlex.quote(str(folder / 'site.key'))}"
                     f" --node-config {shlex.quote(node_cfg)}\n")
    os.chmod(start, 0o700)
    print(f"site {policy['site']} is set up (node {kit.get('node_id')}, residency {kit.get('residency')}).")
    ts = kit.get("tailscale")
    step = 1
    if ts:
        if time.time() > float(ts.get("valid_until", 0)):
            print("the kit's Tailscale key has expired (they last an hour): ask the operator for a new kit")
            return 1
        print(f"{step}. join the private network (once; the key works one time only):")
        print(f"   sudo tailscale up --auth-key={ts['auth_key']} --advertise-tags={','.join(ts['tags'])}"
              f" --hostname={ts['hostname']}")
        step += 1
    else:
        print(f"{step}. the operator will give this machine Tailscale access with tag:guest-site")
        step += 1
    print(f"{step}. start the site (keep it running; add your datasets and approvals first):")
    print(f"   {start}")
    print(f"then delete {kit_path}: it holds a one-time key and is not needed again.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m fedfleet.site_cli", description=__doc__.split("\n")[0])
    ap.add_argument("--policy", default=sp.DEFAULT_PATH, help=f"policy file (default {sp.DEFAULT_PATH})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="create this site's policy file and key pair")
    p.add_argument("--name", required=True)
    p.add_argument("--allow-builtin", action="store_true",
                   help="also run FedFleet's built-in tasks (they need node config partition-id)")
    sub.add_parser("public-key", help="print this site's public key and its fingerprint")
    p = sub.add_parser("setup", help="prepare this site from the startup kit the console gave")
    p.add_argument("--kit", required=True)
    p.add_argument("--port", type=int, help="local port for this site's Flower process (only if this "
                   "machine runs more than one site; FEDFLEET_SITE_PORT overrides it at start)")
    p = sub.add_parser("add-dataset", help="tell FedFleet where a dataset is on this machine")
    p.add_argument("name")
    p.add_argument("path")
    p.add_argument("--format", required=True, choices=("image-folder", "csv", "npz"))
    p.add_argument("--label-column", default="label")
    p = sub.add_parser("review", help="show a model description without approving it")
    p.add_argument("spec_file")
    p = sub.add_parser("approve", help="approve a model description for this site's data")
    p.add_argument("spec_file")
    p.add_argument("--yes", action="store_true", help="do not ask (for scripts)")
    p = sub.add_parser("revoke", help="withdraw an approval")
    p.add_argument("hash")
    p = sub.add_parser("privacy", help="the least privacy this site accepts for any run")
    p.add_argument("--require-dp", action="store_true")
    p.add_argument("--min-noise", type=float, help="smallest DP noise multiplier accepted")
    p.add_argument("--dp-mode", choices=("central", "local"), help="local: noise must be added on this site")
    p.add_argument("--max-epsilon", type=float, help="the run must stop before epsilon passes this")
    p.add_argument("--require-secagg", action="store_true")
    p.add_argument("--clear", action="store_true", help="remove the floor")
    sub.add_parser("show", help="this site's datasets, approvals and privacy floor")
    a = ap.parse_args(argv)
    path = Path(a.policy).expanduser()

    try:
        if a.cmd == "init":
            if path.exists():
                print(f"{path} already exists")
                return 1
            if not all(c.isalnum() or c == "-" for c in a.name) or a.name != a.name.lower():
                print("name: lower-case letters, digits and hyphens")
                return 1
            policy = {"site": a.name, "datasets": {}, "approved_specs": {}}
            if not a.allow_builtin:
                policy["builtin_tasks"] = []
            sp.save(path, policy)
            os.chmod(path.parent, 0o700)
            print(f"created {path}")
            key = _make_key(path.parent, a.name)
            print("public key (send it to the FedFleet operator, who adds this site):")
            print(key)
            print(f"fingerprint: {_fingerprint(key)}  (read this out when the operator asks)")
            return 0
        policy = sp.load(path)
        if policy is None:
            print(f"no policy at {path}; run init first")
            return 1
        if a.cmd == "public-key":
            key = _make_key(path.parent, policy["site"])
            print(key)
            print(f"fingerprint: {_fingerprint(key)}")
        elif a.cmd == "setup":
            return _setup(path, policy, Path(a.kit).expanduser(), a.port)
        elif a.cmd == "add-dataset":
            data = Path(a.path).expanduser().resolve()
            if not data.exists():
                print(f"{data} does not exist")
                return 1
            if not all(c.isalnum() or c in "-_" for c in a.name):
                print("dataset name: letters, digits, - and _ only")
                return 1
            entry = {"path": str(data), "format": a.format}
            if a.format == "csv":
                entry["label_column"] = a.label_column
            policy["datasets"][a.name] = entry
            sp.save(path, policy)
            print(f"dataset {a.name}: {data} ({a.format})")
        elif a.cmd in ("review", "approve"):
            info = check(Path(a.spec_file).read_text())
            _review(info)
            if a.cmd == "review":
                return 0
            if info["hash"] in policy["approved_specs"]:
                print("already approved")
                return 0
            if not a.yes and input("approve this model for this site's data? [y/N] ").strip().lower() != "y":
                print("not approved")
                return 1
            sp.approve(path, Path(a.spec_file).read_text())
            print("approved")
        elif a.cmd == "revoke":
            if policy["approved_specs"].pop(a.hash, None) is None:
                print("no such approval")
                return 1
            sp.save(path, policy)
            print("revoked")
        elif a.cmd == "privacy":
            if a.clear:
                policy.pop("privacy", None)
                sp.save(path, policy)
                print("privacy floor removed")
                return 0
            floor = {k: v for k, v in (("require_dp", a.require_dp or None), ("min_noise_multiplier", a.min_noise),
                                       ("dp_mode", a.dp_mode), ("max_epsilon", a.max_epsilon),
                                       ("require_secagg", a.require_secagg or None)) if v is not None}
            if not floor:
                print("give at least one rule, or --clear")
                return 1
            policy["privacy"] = sp.validate_floor(floor)
            sp.save(path, policy)
            print("privacy floor: " + ", ".join(f"{k}={v}" for k, v in floor.items()))
        elif a.cmd == "show":
            print(f"site {policy.get('site')}  ({path})")
            for n, d in sorted(policy["datasets"].items()):
                print(f"  dataset  {n:<16} {d.get('format'):<13} {d.get('path')}")
            for h, d in sorted(policy["approved_specs"].items(), key=lambda kv: kv[1].get("approved_at", 0)):
                print(f"  approved {h[:12]}  {d.get('name')}  ({d.get('params', 0):,} parameters)")
            if policy.get("privacy"):
                print("  privacy floor: " + ", ".join(f"{k}={v}" for k, v in policy["privacy"].items()))
            if policy.get("builtin_tasks") is not None:
                print(f"  built-in tasks allowed: {', '.join(policy['builtin_tasks']) or 'none'}")
    except (SpecError, sp.SitePolicyError, OSError) as e:
        print(f"error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
