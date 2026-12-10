"""Task model-spec: a model described as data (fedfleet/spec.py), trained on each site's own data.

The run config carries the description (model-spec, its canonical JSON) and the name of a
dataset (dataset). Each site looks the dataset up in its own policy file, after checking that it
approved exactly this description (fedfleet/site_policy.py); the ClientApp passes the result in
as site-dataset. FedFleet's code builds the model from the listed layer types: nothing the user
wrote is run.

Test set on the aggregator: ~/fedfleet-data/<dataset>-test.npz (arrays x and y, as for the npz
format) if the operator placed one there; then accuracy is measured centrally as for the other
tasks. Without it public_test_set returns None, and accuracy is the sites' own test splits,
weighted by size (not available under DP or SecAgg+, which turn site evaluation off).
"""
from __future__ import annotations

import json
from pathlib import Path

import torch
from torch import nn

from fedfleet import datasets as _ds
from fedfleet.spec import check

NAME = "model-spec"
TITLE = "Your own model: a described network on each site's own data"
DESCRIPTION = ("A classifier described as a list of standard layers (convolution, pooling, linear, "
               "normalisation, activations, dropout), trained on data each site keeps in a standard "
               "format. Sites approve each description by its hash before it can touch their data.")
DATA = "each site's own dataset (image folder, CSV or .npz), named in the site's policy file"
SUPPORTS_HEAD_ONLY = False


def _spec(cfg) -> dict:
    return check(str(cfg.get("model-spec", "")))["spec"]


def num_classes(cfg) -> int:
    return len(_spec(cfg)["classes"])


def build_from_spec(spec: dict) -> nn.Module:
    channels, mods = spec["input"][0], []
    for ly in spec["layers"]:
        t = ly["type"]
        if t == "conv2d":
            mods.append(nn.Conv2d(channels, ly["out"], ly["kernel"], ly["stride"], ly["padding"]))
            channels = ly["out"]
        elif t == "maxpool2d":
            mods.append(nn.MaxPool2d(ly["kernel"], ly["stride"] or ly["kernel"]))
        elif t == "avgpool2d":
            mods.append(nn.AvgPool2d(ly["kernel"], ly["stride"] or ly["kernel"]))
        elif t == "globalavgpool2d":
            mods += [nn.AdaptiveAvgPool2d(1), nn.Flatten()]
        elif t == "flatten":
            mods.append(nn.Flatten())
        elif t == "linear":
            mods.append(("linear", ly["out"]))  # in-size traced below
        elif t == "layernorm":
            mods.append(("layernorm", None))
        elif t == "relu":
            mods.append(nn.ReLU())
        elif t == "gelu":
            mods.append(nn.GELU())
        elif t == "tanh":
            mods.append(nn.Tanh())
        elif t == "dropout":
            mods.append(nn.Dropout(ly["p"]))
    # Linear and layernorm sizes depend on the flattened width: trace it with a dummy input.
    x = torch.zeros(1, *spec["input"])
    built = []
    for m in mods:
        if isinstance(m, tuple):
            kind, out = m
            m = nn.Linear(x.shape[1], out) if kind == "linear" else nn.LayerNorm(x.shape[1])
        built.append(m)
        with torch.no_grad():
            x = m(x)
    torch.manual_seed(1234)               # identical starting weights on every node
    model = nn.Sequential(*built)
    for m in model.modules():             # initialise in a fixed order, after tracing
        if m is not model and hasattr(m, "reset_parameters"):
            m.reset_parameters()
    return model


def build_model(cfg):
    return build_from_spec(_spec(cfg))


def exchanged(model, head_only: bool):
    return model


def trainable(model, head_only: bool):
    model.train()
    return list(model.parameters())


def site_loaders(partition_id: int, num_partitions: int, cfg):
    spec = _spec(cfg)
    entry = json.loads(str(cfg.get("site-dataset") or "{}"))
    if not entry:
        raise _ds.DatasetError("no site dataset: the ClientApp must admit the run first")
    x, y, skipped = _ds.load(entry, spec["input"], spec["classes"])
    if skipped:
        print(f"[FedFleet] site data: {skipped} samples skipped (label not one of the model's classes)")
    return _ds.split_loaders(x, y, int(cfg.get("batch-size", 64)))


def public_test_set(cfg):
    name = str(cfg.get("dataset", ""))
    path = Path(f"~/fedfleet-data/{name}-test.npz").expanduser()
    if not name or "/" in name or not path.is_file():
        return None
    spec = _spec(cfg)
    x, y, _ = _ds.load({"path": str(path), "format": "npz"}, spec["input"], spec["classes"])
    return torch.utils.data.TensorDataset(torch.from_numpy(x), torch.from_numpy(y))
