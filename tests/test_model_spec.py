"""Model descriptions (fedfleet/spec.py), site data formats, site policy and the site tool."""
from __future__ import annotations

import json

import numpy as np
import pytest
import torch

from fedfleet import datasets, site_cli, site_policy
from fedfleet.spec import MAX_PARAMS, SpecError, check, spec_hash
from fedfleet.tasks import get_task
from fedfleet.tasks.model_spec import build_from_spec

CNN = {"name": "tiny-cnn", "input": [1, 16, 16], "classes": ["a", "b", "c"],
       "layers": [{"type": "conv2d", "out": 8, "padding": 1}, {"type": "relu"},
                  {"type": "maxpool2d"}, {"type": "conv2d", "out": 8, "kernel": 3}, {"type": "gelu"},
                  {"type": "globalavgpool2d"}, {"type": "linear", "out": 16}, {"type": "layernorm"},
                  {"type": "tanh"}, {"type": "dropout", "p": 0.1}, {"type": "linear", "out": 3}]}
MLP = {"name": "mlp", "input": [4], "classes": ["no", "yes"],
       "layers": [{"type": "linear", "out": 8}, {"type": "relu"}, {"type": "linear", "out": 2}], "lr": 0.01}


def test_check_fills_defaults_and_counts_like_pytorch():
    for spec in (CNN, MLP, {**CNN, "layers": CNN["layers"][:3] + [{"type": "flatten"},
                                                                   {"type": "linear", "out": 3}]}):
        info = check(spec)
        model = build_from_spec(info["spec"])
        assert info["params"] == sum(p.numel() for p in model.parameters())
        assert model(torch.zeros(2, *spec["input"])).shape == (2, len(spec["classes"]))
        assert info["hash"] == spec_hash(json.dumps(spec)) and len(info["hash"]) == 64
    assert check(CNN)["spec"]["layers"][0] == {"type": "conv2d", "out": 8, "kernel": 3, "stride": 1, "padding": 1}
    assert check(MLP)["spec"]["lr"] == 0.01 and check(CNN)["spec"]["lr"] == 0.001


def test_hash_covers_every_detail_and_ignores_formatting():
    h = spec_hash(CNN)
    assert spec_hash(json.dumps(CNN, indent=4)) == h
    assert spec_hash({**CNN, "layers": [{**CNN["layers"][0], "kernel": 3}] + CNN["layers"][1:]}) == h  # default
    assert spec_hash({**CNN, "classes": ["a", "c", "b"]}) != h
    assert spec_hash({**CNN, "lr": 0.002}) != h


@pytest.mark.parametrize("bad, word", [
    ({**MLP, "extra": 1}, "unknown fields"),
    ({**MLP, "name": "Bad Name"}, "name"),
    ({**MLP, "input": [2, 8, 8]}, "channels"),
    ({**MLP, "classes": ["x"]}, "classes"),
    ({**MLP, "classes": ["x", "x"]}, "different"),
    ({**MLP, "layers": [{"type": "lambda", "code": "import os"}]}, "type must be one of"),
    ({**MLP, "layers": [{"type": "linear", "out": 2, "bias": False}]}, "unknown fields"),
    ({**MLP, "layers": [{"type": "linear"}]}, "required"),
    ({**MLP, "layers": [{"type": "linear", "out": 2.5}]}, "integer"),
    ({**MLP, "layers": [{"type": "linear", "out": True}]}, "integer"),
    ({**MLP, "layers": [{"type": "conv2d", "out": 4}]}, "image-shaped"),
    ({**CNN, "layers": [{"type": "linear", "out": 3}]}, "flatten"),
    ({**MLP, "layers": [{"type": "linear", "out": 3}]}, "one per class"),
    ({**MLP, "layers": [{"type": "linear", "out": 2}, {"type": "relu"}]}, "last layer"),
    ({**CNN, "layers": [{"type": "conv2d", "out": 4, "kernel": 11}] * 3}, "too small"),
    ({**MLP, "input": [4096], "layers": [{"type": "linear", "out": 4096}, {"type": "linear", "out": 2}]}, "limit"),
    ({**MLP, "lr": 5}, "lr"),
])
def test_refusals(bad, word):
    with pytest.raises(SpecError, match=word):
        check(bad)
    assert MAX_PARAMS == 5_000_000


def test_not_json():
    with pytest.raises(SpecError, match="not valid JSON"):
        check("{not json")


def test_dataset_formats(tmp_path):
    from PIL import Image
    for cls in ("a", "b", "c", "other"):
        (tmp_path / "img" / cls).mkdir(parents=True)
        for i in range(3):
            Image.new("RGB", (20, 24), (i * 40, 10, 200)).save(tmp_path / "img" / cls / f"{i}.png")
    x, y, skipped = datasets.load({"path": str(tmp_path / "img"), "format": "image-folder"}, [1, 16, 16], ["a", "b", "c"])
    assert x.shape == (9, 1, 16, 16) and sorted(set(y.tolist())) == [0, 1, 2] and skipped == 3
    assert -1.0 <= x.min() and x.max() <= 1.0
    (tmp_path / "t.csv").write_text("f1,f2,f3,f4,label\n1,2,3,4,yes\n0,0,0,1,no\n1,1,1,1,1\n2,2,2,2,maybe\n")
    x, y, skipped = datasets.load({"path": str(tmp_path / "t.csv"), "format": "csv"}, [4], ["no", "yes"])
    assert x.shape == (3, 4) and y.tolist() == [1, 0, 1] and skipped == 1
    np.savez(tmp_path / "d.npz", x=np.zeros((5, 4), np.float32), y=np.array([0, 1, 1, 0, 7]))
    x, y, skipped = datasets.load({"path": str(tmp_path / "d.npz"), "format": "npz"}, [4], ["no", "yes"])
    assert x.shape == (4, 4) and skipped == 1
    np.savez(tmp_path / "obj.npz", x=np.array([object()], dtype=object), y=np.array([0]))
    with pytest.raises(ValueError):          # pickled objects are never loaded
        datasets.load({"path": str(tmp_path / "obj.npz"), "format": "npz"}, [4], ["no", "yes"])
    for entry, shape, word in (({"path": str(tmp_path / "t.csv"), "format": "csv"}, [5], "feature columns"),
                               ({"path": str(tmp_path / "t.csv"), "format": "csv"}, [1, 8, 8], "flat input"),
                               ({"path": str(tmp_path / "nope"), "format": "csv"}, [4], "does not exist"),
                               ({"path": str(tmp_path / "d.npz"), "format": "zip"}, [4], "format")):
        with pytest.raises(datasets.DatasetError, match=word):
            datasets.load(entry, shape, ["no", "yes"])
    tr, te = datasets.split_loaders(np.zeros((10, 4), np.float32), np.zeros(10, np.int64), 4)
    assert len(tr.dataset) == 8 and len(te.dataset) == 2


def test_site_policy_rules(tmp_path):
    pol = tmp_path / "policy.json"
    node = {"policy-path": str(pol)}
    spec_json = check(MLP)["json"]
    cfg = {"model-spec": spec_json, "dataset": "tab"}
    assert site_policy.admit("radioml-vit", {}, node) == {}                 # no file: built-ins as before
    with pytest.raises(site_policy.SitePolicyError, match="only runs built-in tasks"):
        site_policy.admit("model-spec", cfg, node)
    site_policy.save(pol, {"site": "s1", "datasets": {"tab": {"path": "/x.csv", "format": "csv"},
                                                      "cifar10": {"path": "/c.tar.gz"}},
                           "approved_specs": {}, "builtin_tasks": ["cifar10-cnn"]})
    assert oct(pol.stat().st_mode & 0o777) == "0o600"
    with pytest.raises(site_policy.SitePolicyError, match="does not run task radioml-vit"):
        site_policy.admit("radioml-vit", {}, node)
    assert site_policy.admit("cifar10-cnn", {}, node) == {"data-path": "/c.tar.gz"}
    with pytest.raises(site_policy.SitePolicyError, match="has not approved model mlp"):
        site_policy.admit("model-spec", cfg, node)
    site_policy.approve(pol, spec_json)
    out = site_policy.admit("model-spec", cfg, node)
    assert json.loads(out["site-dataset"])["format"] == "csv" and out["spec-hash"] == check(MLP)["hash"]
    with pytest.raises(site_policy.SitePolicyError, match="no dataset named"):
        site_policy.admit("model-spec", {**cfg, "dataset": "other"}, node)
    changed = json.dumps({**MLP, "lr": 0.02})                                # one detail changed
    with pytest.raises(site_policy.SitePolicyError, match="has not approved"):
        site_policy.admit("model-spec", {**cfg, "model-spec": changed}, node)


def test_site_cli_flow(tmp_path, capsys):
    pol = str(tmp_path / "p.json")
    (tmp_path / "m.json").write_text(json.dumps(MLP))
    (tmp_path / "d.csv").write_text("a,b,c,d,label\n1,2,3,4,yes\n")
    assert site_cli.main(["--policy", pol, "show"]) == 1
    assert site_cli.main(["--policy", pol, "init", "--name", "clinic"]) == 0
    assert site_cli.main(["--policy", pol, "add-dataset", "tab", str(tmp_path / "d.csv"), "--format", "csv"]) == 0
    assert site_cli.main(["--policy", pol, "review", str(tmp_path / "m.json")]) == 0
    assert check(MLP)["hash"] in capsys.readouterr().out
    assert site_cli.main(["--policy", pol, "approve", str(tmp_path / "m.json"), "--yes"]) == 0
    assert site_cli.main(["--policy", pol, "show"]) == 0
    out = capsys.readouterr().out
    assert "clinic" in out and check(MLP)["hash"][:12] in out and "tab" in out
    assert site_cli.main(["--policy", pol, "revoke", check(MLP)["hash"]]) == 0
    assert site_policy.load(tmp_path / "p.json")["approved_specs"] == {}


def test_model_spec_task_trains_on_site_data(tmp_path):
    t = get_task("model-spec")
    rng = np.random.default_rng(0)
    y = rng.integers(0, 2, 200)
    x = rng.normal(size=(200, 4)).astype(np.float32) + y[:, None] * 2.0
    np.savez(tmp_path / "d.npz", x=x, y=y)
    cfg = {"model-spec": check(MLP)["json"], "dataset": "tab", "batch-size": 32,
           "site-dataset": json.dumps({"path": str(tmp_path / "d.npz"), "format": "npz"})}
    from fedfleet.task import evaluate, train
    model = t.build_model(cfg)
    tr, te = t.site_loaders(0, 1, cfg)
    train(model, tr, 5, 0.01, False, torch.device("cpu"), params=t.trainable(model, False))
    assert evaluate(model, te, torch.device("cpu"))[1] > 0.8
    assert t.public_test_set(cfg) is None and t.num_classes(cfg) == 2


@pytest.mark.parametrize("floor, cfg, ok, word", [
    ({"require_dp": True}, {}, False, "only takes part with differential privacy"),
    ({"require_dp": True}, {"dp": True, "dp-noise-multiplier": 0.0}, False, "differential privacy"),
    ({"require_dp": True}, {"dp": True, "dp-noise-multiplier": 0.2}, True, ""),
    ({"min_noise_multiplier": 1.0}, {"dp": True, "dp-noise-multiplier": 0.5}, False, "at least 1"),
    ({"min_noise_multiplier": 1.0}, {"dp": True, "dp-noise-multiplier": 1.0}, True, ""),
    ({"dp_mode": "local"}, {"dp": True, "dp-noise-multiplier": 1.0, "dp-mode": "central"}, False, "local DP"),
    ({"dp_mode": "local"}, {"dp": True, "dp-noise-multiplier": 1.0, "dp-mode": "local"}, True, ""),
    ({"max_epsilon": 10}, {"dp": True, "dp-noise-multiplier": 1.0}, False, "sets no epsilon limit"),
    ({"max_epsilon": 10}, {"dp": True, "dp-noise-multiplier": 1.0, "dp-max-epsilon": 20.0}, False, "allows 20"),
    ({"max_epsilon": 10}, {"dp": True, "dp-noise-multiplier": 1.0, "dp-max-epsilon": 8.0}, True, ""),
    ({"require_secagg": True}, {}, False, "secure aggregation"),
    ({"require_secagg": True}, {"secagg": True}, True, ""),
])
def test_privacy_floor(tmp_path, floor, cfg, ok, word):
    pol = tmp_path / "p.json"
    site_policy.save(pol, {"site": "s9", "datasets": {}, "approved_specs": {}, "privacy": floor})
    node = {"policy-path": str(pol)}
    if ok:
        assert site_policy.admit("cifar10-cnn", cfg, node) == {}
    else:
        with pytest.raises(site_policy.SitePolicyError, match=word):
            site_policy.admit("cifar10-cnn", cfg, node)


def test_privacy_floor_validation_and_cli(tmp_path, capsys):
    for bad, word in (({"x": 1}, "unknown"), ({"dp_mode": "lots"}, "dp_mode"),
                      ({"min_noise_multiplier": -1}, "above 0"), ({"max_epsilon": True}, "above 0"),
                      ({"dp_mode": "local", "require_secagg": True}, "no run could meet")):
        with pytest.raises(site_policy.SitePolicyError, match=word):
            site_policy.validate_floor(bad)
    pol = str(tmp_path / "p.json")
    assert site_cli.main(["--policy", pol, "init", "--name", "s"]) == 0
    assert site_cli.main(["--policy", pol, "privacy"]) == 1
    assert site_cli.main(["--policy", pol, "privacy", "--dp-mode", "local", "--require-secagg"]) == 1
    assert site_cli.main(["--policy", pol, "privacy", "--min-noise", "1.0", "--dp-mode", "local"]) == 0
    assert site_policy.load(tmp_path / "p.json")["privacy"] == {"min_noise_multiplier": 1.0, "dp_mode": "local"}
    assert site_cli.main(["--policy", pol, "show"]) == 0 and "privacy floor" in capsys.readouterr().out
    assert site_cli.main(["--policy", pol, "privacy", "--clear"]) == 0
    assert "privacy" not in site_policy.load(tmp_path / "p.json")
