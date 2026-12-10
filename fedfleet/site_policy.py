"""A site's own rules, kept on the site: its datasets and the models it agrees to train.

The file (default ~/.fedfleet-site/policy.json; a site can point elsewhere with node config
policy-path) is written by the site's owner with `python -m fedfleet.site_cli`. The aggregator
can neither read nor change it, so no one but the site can approve work on the site's data.

    {"site": "hospital-a",
     "datasets": {"xray": {"path": "/data/xray", "format": "image-folder"}},
     "approved_specs": {"<sha256>": {"name": "xray-cnn", "approved_at": 1796900000.0}},
     "builtin_tasks": ["radioml-vit", "cifar10-cnn"],
     "privacy": {"min_noise_multiplier": 1.0, "dp_mode": "local", "max_epsilon": 10.0}}

Rules, checked by the ClientApp before any data is opened:
  * the privacy floor, if the file has one, for every task: the site takes part only in runs
    at least this private (fields, all optional):
        require_dp            the run must use differential privacy
        min_noise_multiplier  ... with at least this noise multiplier (implies require_dp)
        dp_mode               "local": the noise must be added here, on the site, so the site
                              need not trust the aggregator; "central" or absent: either
        max_epsilon           the run must stop before epsilon passes this (its dp-max-epsilon
                              must be set and no larger; implies require_dp)
        require_secagg        updates must be masked (SecAgg+), so the aggregator never sees
                              this site's update on its own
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
    if policy and policy.get("privacy"):
        check_floor(policy["privacy"], cfg, site)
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


FLOOR_KEYS = {"require_dp", "min_noise_multiplier", "dp_mode", "max_epsilon", "require_secagg"}


def validate_floor(floor: dict) -> dict:
    """Check a privacy floor's fields and values; returns it unchanged."""
    if not isinstance(floor, dict):
        raise SitePolicyError("privacy floor must be a JSON object")
    extra = set(floor) - FLOOR_KEYS
    if extra:
        raise SitePolicyError(f"privacy floor: unknown fields {', '.join(sorted(extra))}")
    if floor.get("dp_mode") not in (None, "central", "local"):
        raise SitePolicyError("privacy floor: dp_mode must be central or local")
    for k in ("min_noise_multiplier", "max_epsilon"):
        v = floor.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0):
            raise SitePolicyError(f"privacy floor: {k} must be a number above 0")
    if floor.get("dp_mode") == "local" and floor.get("require_secagg"):
        raise SitePolicyError("privacy floor: local DP and SecAgg+ cannot be combined in FedFleet, "
                              "so no run could meet this floor")
    return floor


def check_floor(floor: dict, cfg, site: str) -> None:
    """Refuse a run less private than the site's floor."""
    validate_floor(floor)
    dp = bool(cfg.get("dp", False))
    z = float(cfg.get("dp-noise-multiplier", 0.0) or 0.0) if dp else 0.0
    need_dp = floor.get("require_dp") or floor.get("min_noise_multiplier") or floor.get("max_epsilon") \
        or floor.get("dp_mode") == "local"
    if need_dp and not (dp and z > 0):
        raise SitePolicyError(f"{site} only takes part with differential privacy (its privacy floor)")
    if floor.get("min_noise_multiplier") and z < float(floor["min_noise_multiplier"]):
        raise SitePolicyError(f"{site} needs a noise multiplier of at least {floor['min_noise_multiplier']:g}; "
                              f"this run uses {z:g}")
    if floor.get("dp_mode") == "local" and str(cfg.get("dp-mode", "central")) != "local":
        raise SitePolicyError(f"{site} only takes part with local DP (noise added on the site)")
    if floor.get("max_epsilon"):
        cap = float(cfg.get("dp-max-epsilon", 0.0) or 0.0)
        if not 0 < cap <= float(floor["max_epsilon"]):
            raise SitePolicyError(f"{site} needs the run to stop by epsilon {floor['max_epsilon']:g}; "
                                  + (f"this run allows {cap:g}" if cap else "this run sets no epsilon limit"))
    if floor.get("require_secagg") and not bool(cfg.get("secagg", False)):
        raise SitePolicyError(f"{site} only takes part with secure aggregation (SecAgg+)")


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
