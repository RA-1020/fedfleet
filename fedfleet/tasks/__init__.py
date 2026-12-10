"""Task plug-ins: the model and the data a federation trains on.

FedFleet's platform (aggregation, privacy, compression, checkpoints, metering, the control
API) does not depend on what is being learned. Everything that does lives in one task module
per task, listed in TASKS below. A task module defines:

    NAME, TITLE, DESCRIPTION   identity, shown by the control API and the console
    DATA                       one line on where its data comes from
    SUPPORTS_HEAD_ONLY         True if the model has a frozen part and a small trained head
    num_classes(cfg) -> int
    build_model(cfg) -> nn.Module                identical on the aggregator and every site
    exchanged(model, head_only) -> nn.Module     the part whose weights travel each round
    trainable(model, head_only) -> params        freezes what must not train; returns the rest
    site_loaders(partition_id, num_partitions, cfg) -> (train_loader, test_loader)
    public_test_set(cfg) -> Dataset              the aggregator's fixed test set

The model must be a classifier (logits, cross-entropy): training and evaluation are shared
(fedfleet/task.py). `cfg` is the run config (pyproject.toml [tool.flwr.app.config]).
Adding a task = a new module here plus one line in TASKS; Flower ships the whole app folder
to the sites with every run, so nothing else has to be installed for a new task's code.
"""
from __future__ import annotations

import importlib
from types import ModuleType

DEFAULT_TASK = "radioml-vit"
TASKS = {
    "radioml-vit": "fedfleet.tasks.radioml_vit",
    "cifar10-cnn": "fedfleet.tasks.cifar10_cnn",
    "model-spec": "fedfleet.tasks.model_spec",
}
REQUIRED = ("NAME", "TITLE", "DESCRIPTION", "DATA", "SUPPORTS_HEAD_ONLY", "num_classes",
            "build_model", "exchanged", "trainable", "site_loaders", "public_test_set")


class TaskError(ValueError):
    pass


def get_task(name: str) -> ModuleType:
    """The task module for a run config's `task` value, checked against the interface."""
    if name not in TASKS:
        raise TaskError(f"unknown task {name!r}; known: {', '.join(sorted(TASKS))}")
    mod = importlib.import_module(TASKS[name])
    missing = [a for a in REQUIRED if not hasattr(mod, a)]
    if missing:
        raise TaskError(f"task {name!r} is missing {', '.join(missing)}")
    if mod.NAME != name:
        raise TaskError(f"task module {TASKS[name]} says its name is {mod.NAME!r}, not {name!r}")
    return mod


def task_of(cfg) -> ModuleType:
    return get_task(str(cfg.get("task", DEFAULT_TASK) or DEFAULT_TASK))


def catalog() -> list[dict]:
    """The same as describe(), read from the task files without importing them (no PyTorch):
    for the control API, which lists tasks but never trains. Only literal constants count."""
    import ast
    from pathlib import Path
    here = Path(__file__).resolve().parent
    keys = ("NAME", "TITLE", "DESCRIPTION", "DATA", "SUPPORTS_HEAD_ONLY")
    out = []
    for name in sorted(TASKS):
        tree = ast.parse((here / (TASKS[name].rsplit(".", 1)[1] + ".py")).read_text())
        found = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                    and isinstance(node.targets[0], ast.Name) and node.targets[0].id in keys:
                found[node.targets[0].id] = ast.literal_eval(node.value)
        missing = [k for k in keys if k not in found]
        if missing or found["NAME"] != name:
            raise TaskError(f"task file for {name!r}: missing or non-literal {missing or ['NAME']}")
        out.append({"name": found["NAME"], "title": found["TITLE"], "description": found["DESCRIPTION"],
                    "data": found["DATA"], "supports_head_only": bool(found["SUPPORTS_HEAD_ONLY"])})
    return out


def describe() -> list[dict]:
    """Name, title, description, data and head-only support of every task (for the API)."""
    out = []
    for name in sorted(TASKS):
        t = get_task(name)
        out.append({"name": t.NAME, "title": t.TITLE, "description": t.DESCRIPTION,
                    "data": t.DATA, "supports_head_only": bool(t.SUPPORTS_HEAD_ONLY)})
    return out
