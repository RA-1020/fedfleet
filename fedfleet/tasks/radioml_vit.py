"""Task radioml-vit: radio modulation (RadioML 2016.10a, 11 classes) as spectrograms, Tiny ViT.

The original FedFleet task, unchanged: the backbone is pre-trained on a public hold-out and
frozen; in head-only mode only the 96-64-11 head trains and travels (28,248 bytes per site).
"""
from __future__ import annotations

from fedfleet import data as _data
from fedfleet import model as _model

NAME = "radioml-vit"
TITLE = "Radio signals: Tiny ViT on RadioML spectrograms"
DESCRIPTION = ("Classifies 11 radio modulation types from short I/Q recordings turned into "
               "spectrograms. A frozen pre-trained Tiny Vision Transformer with a small trained head.")
DATA = "RadioML 2016.10a (data-path: the .pkl file); empty data-path = synthetic signals"
SUPPORTS_HEAD_ONLY = True


def num_classes(cfg) -> int:
    return int(cfg.get("num-classes", 11))


def build_model(cfg):
    return _model.build_model(num_classes(cfg), str(cfg.get("backbone-path", "")))


def exchanged(model, head_only: bool):
    return _model.exchanged_module(model, head_only)


def trainable(model, head_only: bool):
    if head_only:
        _model.freeze_backbone(model)
        model.head.train()
        return list(model.head.parameters())
    model.train()
    return list(model.parameters())


def site_loaders(partition_id: int, num_partitions: int, cfg):
    return _data.site_loaders(partition_id=partition_id, num_partitions=num_partitions,
                              data_path=str(cfg.get("data-path", "")), num_classes=num_classes(cfg),
                              alpha=float(cfg.get("dirichlet-alpha", 0.5)),
                              batch_size=int(cfg.get("batch-size", 64)))


def public_test_set(cfg):
    return _data.public_test_set(str(cfg.get("data-path", "")), num_classes(cfg),
                                 str(cfg.get("public-data-path", "")))
