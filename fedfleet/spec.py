"""Model descriptions: a model as data, not code.

A user describes a classifier as JSON built only from the layers listed below. FedFleet's own
code (fedfleet/tasks/model_spec.py) builds it; nothing the user sends is ever executed. This
module checks a description and works out every layer's output shape and the number of
parameters in plain Python, without PyTorch, so the control API can check descriptions cheaply.

    {"name": "xray-cnn", "input": [1, 64, 64], "classes": ["normal", "pneumonia"],
     "layers": [{"type": "conv2d", "out": 16, "kernel": 3, "padding": 1}, {"type": "relu"},
                {"type": "maxpool2d", "kernel": 2}, {"type": "flatten"},
                {"type": "linear", "out": 64}, {"type": "relu"}, {"type": "dropout", "p": 0.2},
                {"type": "linear", "out": 2}],
     "lr": 0.001}

input is [channels, height, width] (images, channels 1 or 3) or [features] (tables). The last
layer must be linear with one output per class. Limits keep a description from defining a model
too big for the sites, or big enough to memorise a site's data: MAX_PARAMS, MAX_LAYERS and the
per-layer bounds in LAYERS.

The hash of a description is SHA-256 over its canonical form (every default filled in, keys
sorted, no spaces). Sites approve descriptions by this hash, and compute it themselves from what
they receive, so an approval covers exactly one model.
"""
from __future__ import annotations

import hashlib
import json
import re

MAX_PARAMS = 5_000_000
MAX_LAYERS = 32
MAX_WIDTH = 4096                  # channels or features after any layer
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
CLASS = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,39}$")

# type -> {field: (default or None if required, min, max)}
LAYERS: dict[str, dict[str, tuple]] = {
    "conv2d": {"out": (None, 1, 1024), "kernel": (3, 1, 11), "stride": (1, 1, 4), "padding": (0, 0, 5)},
    "maxpool2d": {"kernel": (2, 1, 8), "stride": (0, 0, 8)},      # stride 0 = same as kernel
    "avgpool2d": {"kernel": (2, 1, 8), "stride": (0, 0, 8)},
    "globalavgpool2d": {},
    "flatten": {},
    "linear": {"out": (None, 1, MAX_WIDTH)},
    "layernorm": {},
    "relu": {},
    "gelu": {},
    "tanh": {},
    "dropout": {"p": (0.5, 0.0, 0.9)},
}


class SpecError(ValueError):
    pass


def _num(v, lo, hi, what: str, integer: bool):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (integer and not isinstance(v, int)):
        raise SpecError(f"{what} must be {'an integer' if integer else 'a number'}")
    if not lo <= v <= hi:
        raise SpecError(f"{what} must be between {lo} and {hi}")
    return v


def canonical(spec: dict) -> dict:
    """The description with every default filled in; SpecError if anything is wrong."""
    if not isinstance(spec, dict):
        raise SpecError("a model description is a JSON object")
    extra = set(spec) - {"name", "input", "classes", "layers", "lr"}
    if extra:
        raise SpecError(f"unknown fields: {', '.join(sorted(extra))}")
    name = spec.get("name")
    if not isinstance(name, str) or not NAME.match(name):
        raise SpecError("name: 1-40 lower-case letters, digits or hyphens")
    inp = spec.get("input")
    if not (isinstance(inp, list) and len(inp) in (1, 3)):
        raise SpecError("input must be [features] or [channels, height, width]")
    if len(inp) == 3:
        _num(inp[0], 1, 3, "input channels", True)
        if inp[0] == 2:
            raise SpecError("input channels must be 1 (grey) or 3 (colour)")
        _num(inp[1], 4, 256, "input height", True)
        _num(inp[2], 4, 256, "input width", True)
    else:
        _num(inp[0], 1, MAX_WIDTH, "input features", True)
    classes = spec.get("classes")
    if not (isinstance(classes, list) and 2 <= len(classes) <= 100):
        raise SpecError("classes must be a list of 2 to 100 names")
    for c in classes:
        if not isinstance(c, str) or not CLASS.match(c):
            raise SpecError(f"class name {c!r}: 1-40 letters, digits, spaces, _ . -")
    if len(set(classes)) != len(classes):
        raise SpecError("class names must be different")
    layers = spec.get("layers")
    if not (isinstance(layers, list) and 1 <= len(layers) <= MAX_LAYERS):
        raise SpecError(f"layers must be a list of 1 to {MAX_LAYERS} layers")
    out_layers = []
    for i, layer in enumerate(layers, 1):
        if not isinstance(layer, dict) or layer.get("type") not in LAYERS:
            raise SpecError(f"layer {i}: type must be one of {', '.join(LAYERS)}")
        fields = LAYERS[layer["type"]]
        extra = set(layer) - {"type", *fields}
        if extra:
            raise SpecError(f"layer {i} ({layer['type']}): unknown fields {', '.join(sorted(extra))}")
        full = {"type": layer["type"]}
        for f, (default, lo, hi) in fields.items():
            if f not in layer and default is None:
                raise SpecError(f"layer {i} ({layer['type']}): {f} is required")
            full[f] = _num(layer.get(f, default), lo, hi, f"layer {i} ({layer['type']}) {f}", f != "p")
        out_layers.append(full)
    lr = _num(spec.get("lr", 0.001), 1e-5, 0.1, "lr", False)
    return {"name": name, "input": list(inp), "classes": list(classes), "layers": out_layers, "lr": float(lr)}


def shapes(spec: dict) -> tuple[list[dict], int]:
    """Per-layer output shapes and parameters of a canonical description, and the total."""
    shape = list(spec["input"])
    rows, total = [], 0
    for i, ly in enumerate(spec["layers"], 1):
        t, params = ly["type"], 0
        if t == "conv2d":
            if len(shape) != 3:
                raise SpecError(f"layer {i} (conv2d) needs an image-shaped input, not {shape}")
            c, h, w = shape
            k, s, p = ly["kernel"], ly["stride"], ly["padding"]
            h, w = (h + 2 * p - k) // s + 1, (w + 2 * p - k) // s + 1
            if h < 1 or w < 1:
                raise SpecError(f"layer {i} (conv2d): the image is too small for kernel {k}")
            params = ly["out"] * c * k * k + ly["out"]
            shape = [ly["out"], h, w]
        elif t in ("maxpool2d", "avgpool2d"):
            if len(shape) != 3:
                raise SpecError(f"layer {i} ({t}) needs an image-shaped input, not {shape}")
            k, s = ly["kernel"], ly["stride"] or ly["kernel"]
            h, w = (shape[1] - k) // s + 1, (shape[2] - k) // s + 1
            if h < 1 or w < 1:
                raise SpecError(f"layer {i} ({t}): the image is too small for kernel {k}")
            shape = [shape[0], h, w]
        elif t == "globalavgpool2d":
            if len(shape) != 3:
                raise SpecError(f"layer {i} (globalavgpool2d) needs an image-shaped input")
            shape = [shape[0]]
        elif t == "flatten":
            n = 1
            for d in shape:
                n *= d
            shape = [n]
        elif t == "linear":
            if len(shape) != 1:
                raise SpecError(f"layer {i} (linear) needs a flat input: add a flatten layer first")
            params = shape[0] * ly["out"] + ly["out"]
            shape = [ly["out"]]
        elif t == "layernorm":
            if len(shape) != 1:
                raise SpecError(f"layer {i} (layernorm) needs a flat input")
            params = 2 * shape[0]
        if (len(shape) == 1 and shape[0] > MAX_WIDTH * 64) or (len(shape) == 3 and shape[0] > 1024):
            raise SpecError(f"layer {i} ({t}): output {shape} is too large")
        total += params
        rows.append({"layer": i, "type": t, "out_shape": list(shape), "params": params})
    last = spec["layers"][-1]
    if last["type"] != "linear" or shape != [len(spec["classes"])]:
        raise SpecError(f"the last layer must be linear with {len(spec['classes'])} outputs "
                        "(one per class)")
    if total > MAX_PARAMS:
        raise SpecError(f"{total:,} parameters; the limit is {MAX_PARAMS:,}")
    return rows, total


def canonical_json(spec: dict) -> str:
    return json.dumps(canonical(spec), sort_keys=True, separators=(",", ":"))


def spec_hash(spec_or_json) -> str:
    """SHA-256 (hex) of the canonical form of a description (a dict or its JSON text)."""
    spec = json.loads(spec_or_json) if isinstance(spec_or_json, str) else spec_or_json
    return hashlib.sha256(canonical_json(spec).encode()).hexdigest()


def check(spec_or_json) -> dict:
    """Validate a description: its canonical form, JSON, hash, per-layer shapes and size."""
    try:
        spec = json.loads(spec_or_json) if isinstance(spec_or_json, str) else spec_or_json
    except json.JSONDecodeError as e:
        raise SpecError(f"not valid JSON: {e.msg}") from None
    c = canonical(spec)
    rows, total = shapes(c)
    text = json.dumps(c, sort_keys=True, separators=(",", ":"))
    return {"spec": c, "json": text, "hash": hashlib.sha256(text.encode()).hexdigest(),
            "layers": rows, "params": total, "update_bytes": 4 * total}
