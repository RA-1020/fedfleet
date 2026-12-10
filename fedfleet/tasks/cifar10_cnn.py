"""Task cifar10-cnn: colour images (CIFAR-10, 10 classes), a small CNN trained end to end.

The second task, there to show that FedFleet is not tied to radio data or to head-only
training: every weight trains and travels each round (about 0.76 MB per site), so the
compression modes matter here.

Data: data-path = the CIFAR-10 python archive (cifar-10-python.tar.gz) or the folder
cifar-10-batches-py extracted from it; scripts/fetch_dataset.py cifar10 downloads and checks
it. Empty data-path = synthetic images (plumbing tests only).
Split: the official 50,000 training images are divided between the sites with the same
Dirichlet label split as the radio task (non-IID), each site keeping 80% for training and 20%
for its own evaluation; the official 10,000 test images are the aggregator's test set.
"""
from __future__ import annotations

import os
import pickle
import tarfile

import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

from fedfleet.data import SEED, dirichlet_partition

NAME = "cifar10-cnn"
TITLE = "Images: small CNN on CIFAR-10"
DESCRIPTION = ("Classifies 32x32 colour photos into 10 classes (plane, car, bird, cat, deer, dog, "
               "frog, horse, ship, truck). A 3-layer CNN, every weight trained at the sites.")
DATA = "CIFAR-10 (data-path: cifar-10-python.tar.gz or cifar-10-batches-py); empty = synthetic images"
SUPPORTS_HEAD_ONLY = False
MEAN = torch.tensor([0.4914, 0.4822, 0.4465]).view(1, 3, 1, 1)
STD = torch.tensor([0.2470, 0.2435, 0.2616]).view(1, 3, 1, 1)
_CACHE: dict[str, tuple] = {}


def num_classes(cfg) -> int:
    return 10


class SmallCNN(nn.Module):
    def __init__(self, classes: int = 10) -> None:
        super().__init__()
        def block(cin, cout):
            return nn.Sequential(nn.Conv2d(cin, cout, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2))
        self.features = nn.Sequential(block(3, 32), block(32, 64), block(64, 64))   # 32 -> 4
        self.classifier = nn.Sequential(nn.Flatten(), nn.Linear(64 * 4 * 4, 128), nn.ReLU(),
                                        nn.Linear(128, classes))

    def forward(self, x):
        return self.classifier(self.features(x))


def build_model(cfg):
    torch.manual_seed(1234)           # identical starting weights on every node
    return SmallCNN(num_classes(cfg))


def exchanged(model, head_only: bool):
    return model                      # no frozen part: the whole model travels


def trainable(model, head_only: bool):
    model.train()
    return list(model.parameters())


def _read_batches(path: str):
    """Train (x, y) and test (x, y) as uint8 NCHW arrays from the archive or folder."""
    path = os.path.expanduser(path)
    names = [f"data_batch_{i}" for i in range(1, 6)] + ["test_batch"]
    raw = {}
    if os.path.isdir(path):
        for n in names:
            with open(os.path.join(path, n), "rb") as f:
                raw[n] = pickle.load(f, encoding="latin1")
    else:
        with tarfile.open(path, "r:gz") as tar:
            for m in tar.getmembers():
                base = os.path.basename(m.name)
                if base in names:
                    raw[base] = pickle.load(tar.extractfile(m), encoding="latin1")
    if set(raw) != set(names):
        raise FileNotFoundError(f"{path} does not hold the six CIFAR-10 batches")
    def stack(keys):
        x = np.concatenate([raw[k]["data"] for k in keys]).reshape(-1, 3, 32, 32)
        y = np.concatenate([np.asarray(raw[k]["labels"], dtype=np.int64) for k in keys])
        return x, y
    return stack(names[:5]), stack(names[5:])


def _synthetic():
    """Small random images, each class with its own colour cast. Plumbing tests only."""
    rng = np.random.default_rng(SEED)
    def make(n):
        y = rng.integers(0, 10, n)
        x = rng.integers(0, 120, (n, 3, 32, 32))
        x[:, 0] += (y * 13)[:, None, None]
        x[:, 2] += ((9 - y) * 13)[:, None, None]
        return x.clip(0, 255).astype(np.uint8), y.astype(np.int64)
    return make(3000), make(600)


def _load(cfg):
    path = str(cfg.get("data-path", ""))
    if path not in _CACHE:
        (xtr, ytr), (xte, yte) = _read_batches(path) if path else _synthetic()
        def norm(x):
            return (torch.from_numpy(x).float() / 255.0 - MEAN) / STD
        _CACHE[path] = (norm(xtr), torch.from_numpy(ytr), norm(xte), torch.from_numpy(yte))
    return _CACHE[path]


def site_loaders(partition_id: int, num_partitions: int, cfg):
    x, y, _, _ = _load(cfg)
    parts = dirichlet_partition(y.numpy(), num_partitions, float(cfg.get("dirichlet-alpha", 0.5)))
    mine = parts[partition_id].copy()
    np.random.default_rng(SEED + 2 + partition_id).shuffle(mine)
    cut = int(len(mine) * 0.8)
    bs = int(cfg.get("batch-size", 64))
    return (DataLoader(TensorDataset(x[mine[:cut]], y[mine[:cut]]), batch_size=bs, shuffle=True),
            DataLoader(TensorDataset(x[mine[cut:]], y[mine[cut:]]), batch_size=256))


def public_test_set(cfg):
    _, _, x, y = _load(cfg)
    return TensorDataset(x, y)
