"""A site's own rules, kept on the site: its datasets and the models it agrees to train.

The file (default ~/.fedfleet-site/policy.json; a site can point elsewhere with node config
policy-path) is written by the site's owner with `python -m fedfleet.site_cli`. The aggregator
can neither read nor change it, so no one but the site can approve work on the site's data.

    {"site": "hospital-a",
     "datasets": {"xray": {"path": "/data/xray", "format": "image-folder"}},
     "approved_specs": {"<sha256>": {"name": "xray-cnn", "approved_at": 1796900000.0}},
     "builtin_tasks": ["radioml-vit", "cifar10-cnn"]}

Rules, checked by the ClientApp before any data is opened:
  * a built-in task (fedfleet/tasks/, code in this repository) runs unless the file lists
    builtin_tasks without it. A site without a file runs built-in tasks only, as before;
  * a described model (task model-spec) runs only if the file approves the hash of exactly the
    description received (the site computes it itself) and lists the dataset the run names.
A refusal raises SitePolicyError; the aggregator logs its reason for that site and round.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from fedfleet.spec import SpecError, check

DEFAULT_PATH = "~/.fedfleet-site/policy.json"
BUILTIN_DATASETS = {"radioml-vit": "radioml2016", "cifar10-cnn": "cifar10"}


class SitePolicyError(PermissionError):
    pass


def policy_path(node_config) -> Path:
    return Path(str((node_config or {}).get("policy-path") or DEFAULT_PATH)).expanduser()


def load(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        p = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise SitePolicyError(f"site policy {path} is unreadable: {e}") from None
    if not isinstance(p, dict):
        raise SitePolicyError(f"site policy {path} is not a JSON object")
    p.setdefault("datasets", {})
    p.setdefault("approved_specs", {})
    return p


def save(path: Path, policy: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(policy, indent=1, sort_keys=True) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def admit(task_name: str, cfg, node_config) -> dict:
    """Check this site's policy for a run; returns run-config overrides for this site.

    Raises SitePolicyError with the reason if the site does not agree to the run."""
    path = policy_path(node_config)
    policy = load(path)
    site = (policy or {}).get("site") or "this site"
    if task_name != "model-spec":
        allowed = (policy or {}).get("builtin_tasks")
        if allowed is not None and task_name not in allowed:
            raise SitePolicyError(f"{site} does not run task {task_name} (not in its builtin_tasks)")
        ds = (policy or {}).get("datasets", {}).get(BUILTIN_DATASETS.get(task_name, ""))
        return {"data-path": str(ds["path"])} if ds and ds.get("path") else {}
    if policy is None:
        raise SitePolicyError(f"no site policy at {path}: this site only runs built-in tasks")
    try:
        info = check(str(cfg.get("model-spec", "")))
    except SpecError as e:
        raise SitePolicyError(f"{site}: the model description is invalid: {e}") from None
    if info["hash"] not in policy["approved_specs"]:
        raise SitePolicyError(f"{site} has not approved model {info['spec']['name']} "
                              f"(hash {info['hash'][:12]}); the site owner approves it with "
                              f"python -m fedfleet.site_cli approve")
    name = str(cfg.get("dataset", ""))
    entry = policy["datasets"].get(name)
    if not entry:
        raise SitePolicyError(f"{site} has no dataset named {name!r}")
    return {"site-dataset": json.dumps(entry), "spec-hash": info["hash"]}


def approve(path: Path, spec_json: str) -> dict:
    """Add a description's hash to the approved list (the site_cli asks the owner first)."""
    info = check(spec_json)
    policy = load(path)
    if policy is None:
        raise SitePolicyError(f"no site policy at {path}; create it with site_cli init")
    policy["approved_specs"][info["hash"]] = {"name": info["spec"]["name"], "params": info["params"],
                                              "approved_at": round(time.time(), 3)}
    save(path, policy)
    return info
