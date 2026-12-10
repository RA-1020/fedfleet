"""A site's own data in a standard format, for tasks described as data (fedfleet/spec.py).

No dataset code comes from the user: a site says where its data is and in which format (its
policy file, fedfleet/site_policy.py), and these loaders read it.

  image-folder  <path>/<class name>/<image files>, one folder per class (.png .jpg .jpeg .bmp);
                images are converted to grey or colour and resized to the model's input.
  csv           a header row; one column holds the label (label_column, default "label") and
                every other column is a number; as many feature columns as the model's input.
  npz           a NumPy .npz file with arrays x (samples first, then the model's input shape)
                and y (labels); read with allow_pickle=False, so it can hold no code.

Labels are matched to the model's class names, so every site counts the classes the same way;
an integer label is taken as an index into the class list. Rows with a label that is not one of
the classes are skipped and counted. Each site keeps 80% for training and 20% for its own test.
"""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import torch
from torch.utils.data import DataLoader, TensorDataset

FORMATS = ("image-folder", "csv", "npz")
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp"}
MAX_SAMPLES = 100_000
SEED = 1234


class DatasetError(ValueError):
    pass


def _label_index(value, classes: list[str]) -> int | None:
    s = str(value).strip()
    if s in classes:
        return classes.index(s)
    try:
        i = int(float(s))
    except ValueError:
        return None
    return i if 0 <= i < len(classes) and float(s) == i else None


def _images(root: Path, shape: list[int], classes: list[str]):
    from PIL import Image
    c, h, w = shape
    xs, ys, skipped = [], [], 0
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        if folder.name not in classes:
            skipped += sum(1 for _ in folder.iterdir())
            continue
        label = classes.index(folder.name)
        for f in sorted(folder.iterdir()):
            if f.suffix.lower() not in IMAGE_EXT:
                continue
            with Image.open(f) as im:
                im = im.convert("L" if c == 1 else "RGB").resize((w, h))
                a = np.asarray(im, dtype=np.float32) / 255.0
            xs.append(a[None] if c == 1 else a.transpose(2, 0, 1))
            ys.append(label)
            if len(xs) >= MAX_SAMPLES:
                break
    if not xs:
        raise DatasetError(f"no images in class folders under {root} (classes: {', '.join(classes)})")
    x = (np.stack(xs) - 0.5) / 0.5
    return x, np.asarray(ys, dtype=np.int64), skipped


def _csv(path: Path, shape: list[int], classes: list[str], label_column: str):
    xs, ys, skipped = [], [], 0
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or label_column not in reader.fieldnames:
            raise DatasetError(f"{path}: no {label_column!r} column")
        features = [c for c in reader.fieldnames if c != label_column]
        if len(features) != shape[0]:
            raise DatasetError(f"{path}: {len(features)} feature columns, the model takes {shape[0]}")
        for row in reader:
            y = _label_index(row[label_column], classes)
            try:
                x = [float(row[c]) for c in features]
            except (TypeError, ValueError):
                y = None
            if y is None:
                skipped += 1
                continue
            xs.append(x)
            ys.append(y)
            if len(xs) >= MAX_SAMPLES:
                break
    if not xs:
        raise DatasetError(f"{path}: no usable rows")
    return np.asarray(xs, dtype=np.float32), np.asarray(ys, dtype=np.int64), skipped


def _npz(path: Path, shape: list[int], classes: list[str]):
    with np.load(path, allow_pickle=False) as z:
        if "x" not in z or "y" not in z:
            raise DatasetError(f"{path}: needs arrays named x and y")
        x, y = z["x"][:MAX_SAMPLES], z["y"][:MAX_SAMPLES]
    if tuple(x.shape[1:]) != tuple(shape):
        raise DatasetError(f"{path}: x has shape {tuple(x.shape[1:])} per sample, the model takes {tuple(shape)}")
    idx = [_label_index(v, classes) for v in y.tolist()]
    keep = [i for i, v in enumerate(idx) if v is not None]
    if not keep:
        raise DatasetError(f"{path}: no labels match the model's classes")
    return (x[keep].astype(np.float32), np.asarray([idx[i] for i in keep], dtype=np.int64),
            len(idx) - len(keep))


def load(entry: dict, shape: list[int], classes: list[str]) -> tuple[np.ndarray, np.ndarray, int]:
    """(x, y, rows skipped) for a site's dataset entry {"path", "format", "label_column"?}."""
    fmt = entry.get("format")
    path = Path(str(entry.get("path", ""))).expanduser()
    if fmt not in FORMATS:
        raise DatasetError(f"format must be one of {', '.join(FORMATS)}")
    if not path.exists():
        raise DatasetError(f"{path} does not exist")
    if fmt == "image-folder":
        if len(shape) != 3:
            raise DatasetError("image-folder data needs a model with an image input [channels, height, width]")
        return _images(path, shape, classes)
    if fmt == "csv":
        if len(shape) != 1:
            raise DatasetError("csv data needs a model with a flat input [features]")
        return _csv(path, shape, classes, str(entry.get("label_column") or "label"))
    return _npz(path, shape, classes)


def split_loaders(x: np.ndarray, y: np.ndarray, batch_size: int, train_fraction: float = 0.8):
    """Shuffle with a fixed seed, keep train_fraction for training and the rest for testing."""
    order = np.random.default_rng(SEED).permutation(len(y))
    cut = max(1, min(len(y) - 1, int(len(y) * train_fraction))) if len(y) > 1 else len(y)
    tx, ty = torch.from_numpy(x[order]), torch.from_numpy(y[order])
    return (DataLoader(TensorDataset(tx[:cut], ty[:cut]), batch_size=batch_size, shuffle=True),
            DataLoader(TensorDataset(tx[cut:], ty[cut:]), batch_size=256))
