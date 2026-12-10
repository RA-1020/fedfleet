"""Task plug-ins (fedfleet/tasks/): registry, interface, both tasks, and resume across tasks."""
from __future__ import annotations

import io
import pickle
import tarfile

import numpy as np
import pytest
import torch

from fedfleet.task import evaluate, train
from fedfleet.tasks import DEFAULT_TASK, TASKS, TaskError, catalog, describe, get_task, task_of

CFG = {"data-path": "", "public-data-path": "", "backbone-path": "", "num-classes": 11,
       "dirichlet-alpha": 0.5, "batch-size": 32}


def test_registry_lists_both_tasks_and_validates():
    assert DEFAULT_TASK == "radioml-vit"
    names = [d["name"] for d in describe()]
    assert names == sorted(TASKS) and {"radioml-vit", "cifar10-cnn", "model-spec"} <= set(names)
    assert task_of({}).NAME == "radioml-vit"
    assert task_of({"task": "cifar10-cnn"}).NAME == "cifar10-cnn"
    with pytest.raises(TaskError, match="unknown task"):
        get_task("mnist")


@pytest.mark.parametrize("name", sorted(set(TASKS) - {"model-spec"}))   # own test: test_model_spec.py
def test_each_task_trains_and_evaluates(name):
    t = get_task(name)
    cfg = dict(CFG, task=name)
    head_only = t.SUPPORTS_HEAD_ONLY
    model = t.build_model(cfg)
    part = t.exchanged(model, head_only)
    before = {k: v.clone() for k, v in part.state_dict().items()}
    tr, te = t.site_loaders(0, 3, cfg)
    loss = train(model, tr, 1, 0.01, head_only, torch.device("cpu"),
                 params=t.trainable(model, head_only))
    assert np.isfinite(loss)
    assert any(not torch.equal(before[k], v) for k, v in part.state_dict().items())
    _, acc = evaluate(model, te, torch.device("cpu"))
    assert 0.0 <= acc <= 1.0
    x, y = t.public_test_set(cfg)[0]
    assert model.eval()(x.unsqueeze(0)).shape == (1, t.num_classes(cfg))
    assert int(y) < t.num_classes(cfg)


def test_radio_head_only_keeps_backbone_frozen():
    t = get_task("radioml-vit")
    model = t.build_model(CFG)
    frozen = {k: v.clone() for k, v in model.backbone.state_dict().items()}
    tr, _ = t.site_loaders(0, 3, CFG)
    train(model, tr, 1, 0.05, True, torch.device("cpu"), params=t.trainable(model, True))
    assert all(torch.equal(frozen[k], v) for k, v in model.backbone.state_dict().items())
    assert t.exchanged(model, True) is model.head


def test_cifar_model_is_identical_everywhere_and_whole():
    t = get_task("cifar10-cnn")
    a, b = t.build_model({}), t.build_model({})
    assert all(torch.equal(a.state_dict()[k], b.state_dict()[k]) for k in a.state_dict())
    assert t.exchanged(a, True) is a and not t.SUPPORTS_HEAD_ONLY
    assert sum(p.numel() for p in a.parameters()) == 188_810


def _fake_cifar(path, n=20):
    rng = np.random.default_rng(0)
    with tarfile.open(path, "w:gz") as tar:
        for name in [f"data_batch_{i}" for i in range(1, 6)] + ["test_batch"]:
            blob = pickle.dumps({"data": rng.integers(0, 256, (n, 3072), dtype=np.uint8),
                                 "labels": list(rng.integers(0, 10, n))})
            info = tarfile.TarInfo(f"cifar-10-batches-py/{name}")
            info.size = len(blob)
            tar.addfile(info, io.BytesIO(blob))


def test_cifar_reads_the_official_archive_layout(tmp_path):
    from fedfleet.tasks import cifar10_cnn
    arch = tmp_path / "cifar-10-python.tar.gz"
    _fake_cifar(arch)
    cfg = {"data-path": str(arch), "batch-size": 8}
    test = cifar10_cnn.public_test_set(cfg)
    assert len(test) == 20 and test[0][0].shape == (3, 32, 32)
    sizes = []
    for pid in range(2):
        tr, te = cifar10_cnn.site_loaders(pid, 2, cfg)
        sizes.append(len(tr.dataset) + len(te.dataset))
    assert sum(sizes) == 100                      # the 5 x 20 training images, split, none lost
    bad = tmp_path / "bad.tar.gz"
    with tarfile.open(bad, "w:gz"):
        pass
    with pytest.raises(FileNotFoundError):
        cifar10_cnn.public_test_set({"data-path": str(bad)})


def test_catalog_matches_imported_tasks_without_importing_them():
    assert catalog() == describe()
