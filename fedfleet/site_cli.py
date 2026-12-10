"""The site owner's tool: this site's datasets and the models it agrees to train.

    python -m fedfleet.site_cli init --name hospital-a
    python -m fedfleet.site_cli add-dataset xray /data/xray --format image-folder
    python -m fedfleet.site_cli review model.json      # what the model is, its size and hash
    python -m fedfleet.site_cli approve model.json     # shows the same, then asks
    python -m fedfleet.site_cli revoke <hash>
    python -m fedfleet.site_cli privacy --min-noise 1.0 --dp-mode local --max-epsilon 10
    python -m fedfleet.site_cli privacy --clear
    python -m fedfleet.site_cli show

Everything is kept in this machine's policy file (fedfleet/site_policy.py; --policy to use
another path). Nothing here contacts the aggregator: approving is the site's own decision, made
on the site. Get a model's description (JSON) from the FedFleet console.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fedfleet import site_policy as sp
from fedfleet.spec import SpecError, check


def _review(info: dict) -> None:
    s = info["spec"]
    print(f"model      {s['name']}")
    print(f"hash       {info['hash']}")
    print(f"input      {s['input']}   classes {', '.join(s['classes'])}")
    print(f"size       {info['params']:,} parameters ({info['update_bytes']:,} bytes sent per round)")
    print("layers")
    for row in info["layers"]:
        print(f"  {row['layer']:>2}  {row['type']:<16} -> {str(row['out_shape']):<16} {row['params']:>10,}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m fedfleet.site_cli", description=__doc__.split("\n")[0])
    ap.add_argument("--policy", default=sp.DEFAULT_PATH, help=f"policy file (default {sp.DEFAULT_PATH})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init", help="create this site's policy file")
    p.add_argument("--name", required=True)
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
            sp.save(path, {"site": a.name, "datasets": {}, "approved_specs": {}})
            print(f"created {path}")
            return 0
        policy = sp.load(path)
        if policy is None:
            print(f"no policy at {path}; run init first")
            return 1
        if a.cmd == "add-dataset":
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
